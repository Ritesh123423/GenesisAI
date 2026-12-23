"""Clause boundaries must not depend on which reader extracted the text.

Poppler keeps the blank lines between clauses; pdfplumber, pypdf and Tesseract
do not. Without numbered-clause splitting a whole page became one passage.
"""

import unittest

from audit_agent.agent.retrieval import _blocks, passages_from

CLAUSES = [
    "SERVICE AGREEMENT\nThis Service Agreement is made between Alpha Limited and Beta LLP.",
    "1. Effective Date. This Agreement takes effect on 1 March 2026.",
    "2. Term. The Agreement continues for a duration of 12 months from the Effective Date.",
    "3. Fees. The Client shall pay a monthly fee of INR 92,500 exclusive of GST.",
    "4. Confidentiality. Each party shall keep information confidential for five years after\ntermination.",
]


class ClauseBoundaryTests(unittest.TestCase):
    def test_same_blocks_with_and_without_blank_lines(self):
        with_blank_lines = _blocks("\n\n".join(CLAUSES))
        without = _blocks("\n".join(CLAUSES))
        self.assertEqual(without, with_blank_lines)
        self.assertIn("3. Fees. The Client shall pay a monthly fee of INR 92,500 exclusive of GST.", without)

    def test_sub_clauses_are_separate(self):
        blocks = _blocks("3.1 Fixed interest: 11.25% per annum on outstanding principal.\n"
                         "3.2 Interest is payable monthly in arrears.\n"
                         "3.3 One-time arrangement fee: NPR 60,000, payable on disbursement.")
        self.assertEqual(len(blocks), 3)
        self.assertTrue(blocks[2].startswith("3.3 One-time arrangement fee"))

    def test_ocr_misreading_of_if_still_starts_a_clause(self):
        blocks = _blocks("4.1 Principal is repaid in 24 instalments.\n4.2 lf a payment date is a holiday, pay the next day.")
        self.assertEqual(len(blocks), 2)

    def test_wrapped_cross_reference_is_not_a_boundary(self):
        text = "The facility is disbursed only after satisfaction of all conditions in Clause\n10. The Lender may waive any of them."
        self.assertEqual(len(_blocks(text)), 1)

    def test_wrapped_numbers_are_not_boundaries(self):
        for text in ("Interest accrues on the outstanding principal at a rate of\n11.25% per annum.",
                     "The security is valued at not less than NPR\n15.5 million at all times.",
                     "The agreement was signed by both of the parties on\n15.01.2026 in Kathmandu."):
            self.assertEqual(len(_blocks(text)), 1, text)

    def test_ocr_line_coordinates_do_not_duplicate_page_text(self):
        page = "3.1 Fixed interest: 11.25% per annum.\n3.2 Interest is payable monthly in arrears."
        lines = [{"text": line, "source_location": {"kind": "ocr_line", "page": 1, "row": n}}
                 for n, line in enumerate(page.splitlines(), 1)]
        passages = passages_from({"sections": [{"text": page, "source_location": {"kind": "page", "page": 1}}, *lines]})
        self.assertEqual([p.text for p in passages], page.splitlines())


if __name__ == "__main__":
    unittest.main()
