"""The clause register keeps every line of an agreement and follows the columns the user asks for."""

import tempfile
import unittest
from pathlib import Path

from audit_agent.tools import clause_register as cr


def page(number, text):
    return {"text": text, "source_location": {"kind": "page", "page": number}}


RENT = {"sections": [page(1, """HOUSE RENT AGREEMENT
This agreement is made on 1 March 2026 between Ram and Sita.
1. RENT
1.1 The monthly rent is NPR 25,000, payable within 7 days.
1.2 A deposit of NPR 50,000 is payable as stated in Clause
2. The deposit is refundable.
2. TERM
The term is 24 months at 5% escalation.
Page 1 of 2"""), page(2, """3. GENERAL
Notices are in writing.
Page 2 of 2""")]}


class ClauseRegisterTests(unittest.TestCase):
    def test_every_line_is_kept_except_page_footers(self):
        rows, removed = cr.clauses(RENT)
        kept = " ".join(f"{r['number']} {r['heading']} {r['text']}" for r in rows)
        for section in RENT["sections"]:
            for line in section["text"].splitlines():
                if line in removed:
                    continue
                for word in line.split():
                    self.assertIn(word.rstrip(".)"), kept, line)
        self.assertEqual(removed, ["Page 1 of 2", "Page 2 of 2"])

    def test_clauses_carry_number_heading_and_page(self):
        rows, _ = cr.clauses(RENT)
        first = next(r for r in rows if r["number"] == "1.1")
        self.assertEqual((first["heading"], first["page"]), ("RENT", 1))
        self.assertNotIn("2", [r["number"] for r in rows if "refundable" in r["text"]])
        self.assertEqual(next(r for r in rows if "Notices" in r["text"])["page"], 2)

    def test_default_register_picks_out_amounts_rates_and_periods(self):
        result = cr.register(RENT)
        row = next(r for r in result["rows"] if r[0] == "2")
        self.assertIn("5%", row[4])
        self.assertIn("24 months", row[5])
        self.assertEqual(row[-1], "")

    def test_requested_columns_are_followed_and_unknown_ones_left_blank(self):
        result = cr.register(RENT, "Give this agreement in excel with columns Clause No, Amount, Due Date and Auditor Remarks.")
        self.assertEqual(result["columns"], ["Clause No", "Amount", "Due Date", "Auditor Remarks"])
        row = next(r for r in result["rows"] if r[0] == "1.1")
        self.assertEqual(row[1:], ["NPR 25,000", "", ""])
        self.assertEqual(result["blank_columns"], ["Auditor Remarks"])

    def test_no_columns_requested(self):
        self.assertIsNone(cr.requested_columns("Summarise this agreement in Word"))


if __name__ == "__main__":
    unittest.main()


class ClauseSlidesTests(unittest.TestCase):
    def test_every_row_reaches_the_slides_with_its_whole_text(self):
        from pptx import Presentation
        from audit_agent.output import model as m
        from audit_agent.output.pptx_writer import render_pptx

        rows = [[str(i), f"Clause {i} " + "the tenant shall keep the premises in good repair " * 6 + f"end{i}"] for i in range(1, 41)]
        report = m.new_report("Agreement summary", "t", "e", "u", [])
        report["sections"] = [m.section("Clause by clause: rent.pdf", {**m.table(["Clause", "Wording"], rows, "Clause register"), "full": True})]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "r.pptx"
            render_pptx(report, path)
            tables = [s.table for slide in Presentation(str(path)).slides for s in slide.shapes if s.has_table]
        shown = [t.cell(r, 1).text for t in tables for r in range(1, len(t.rows))]
        self.assertEqual(shown, [m.clean(r[1]) for r in rows])
        self.assertGreater(len(tables), 1)
