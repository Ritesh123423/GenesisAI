"""The loan review recalculates from the document, flags what disagrees and never guesses."""

import unittest

from audit_agent.agent.engagement_assistant import EngagementAssistantService as Service
from audit_agent.tools import loan_review
from audit_agent.tools.pdf_reader import _ocr_tables, _tesseract_tsv_to_lines


def agreement(second_principal="500", facility="1,000"):
    text = (f"2.1 The Lender grants a term loan facility of NPR {facility} to the Borrower.\n"
            "2.2 One tranche shall be disbursed on 1 January 2026. Scheduled maturity: 1 March 2026.\n"
            "3.1 Fixed interest: 36.5% per annum on outstanding principal, actual days/365.\n"
            "4.1 Principal shall be repaid in 2 consecutive monthly instalments of NPR 500 each.")
    rows = [["1", "1 February 2026", "500", "500"], ["2", "1 March 2026", second_principal, "0"]]
    return {"sections": [{"text": text, "source_location": {"page": 1}}],
            "tables": [{"headers": ["Instalment", "Due date", "Principal (NPR)", "Closing principal (NPR)"],
                        "rows": [{"cells": [{"raw_value": v} for v in row]} for row in rows]}]}


class LoanReviewTests(unittest.TestCase):
    def test_interest_and_checks_come_from_the_document(self):
        result = loan_review.review(agreement())
        self.assertEqual({row[3] for row in result["checks"]} - {"Not checked"}, {"Agrees"})
        # 1,000 x 36.5% x 31/365 = 31.00; then 500 x 36.5% x 28/365 = 14.00
        self.assertEqual([float(row[5]) for row in result["interest"]], [31.0, 14.0])
        self.assertEqual(float(result["interest_total"]), 45.0)

    def test_a_wrong_figure_is_reported(self):
        result = loan_review.review(agreement(second_principal="400"))
        wrong = [row[0] for row in result["checks"] if row[3] == "DOES NOT AGREE"]
        self.assertIn("Total principal in schedule against facility", wrong)
        self.assertTrue(any(row[1] == "Figures" for row in result["points"]))

    def test_nothing_is_guessed_without_a_schedule(self):
        document = agreement()
        document["tables"] = []
        result = loan_review.review(document)
        self.assertEqual(result["interest"], [])
        self.assertIn("Not checked", [row[3] for row in result["checks"]])


class OcrTableTests(unittest.TestCase):
    def test_columns_read_as_separate_blocks_still_form_rows(self):
        head = "level\tblock_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        cells = [(x, y, word) for y, row in ((100, ("Asset", "Model", "Value")), (130, ("Lathe", "ST-20", "9,000")))
                 for x, word in zip((100, 400, 700), row)]
        tsv = head + "".join(f"5\t{x}\t{x}\t{y}\t60\t20\t95\t{word}\n" for x, y, word in sorted(cells))
        tables = _ocr_tables(_tesseract_tsv_to_lines(tsv), 1)
        self.assertEqual(tables[0]["rows"], [["Asset", "Model", "Value"], ["Lathe", "ST-20", "9,000"]])


class DirectAnswerTests(unittest.TestCase):
    def test_help_questions_are_recognised_and_document_questions_are_not(self):
        for text in ("What can you help me with?", "hi", "how can you help me",
                     "hello, can you tell me a little about yourself and this platform"):
            self.assertTrue(Service._HELP.match(text), text)
        for text in ("what can you tell me about clause 3", "help me review this loan", "who are the parties?"):
            self.assertFalse(Service._HELP.match(text), text)

    def test_a_file_that_is_not_attached_is_caught(self):
        self.assertEqual(Service._invented_files("See unclassified_document.pdf.", "loan.pdf"), ["unclassified_document.pdf"])
        self.assertEqual(Service._invented_files("See loan.pdf.", "My loan.pdf"), [])


if __name__ == "__main__":
    unittest.main()


class ClosestClauseTests(unittest.TestCase):
    def test_everyday_words_find_the_agreements_wording(self):
        from audit_agent.tools import clause_register
        document = {"sections": [{"text": "3.1 Fixed interest: 11% per annum.\n"
                                          "8.1 Default interest is 3 points above the rate on overdue amounts.", "source_location": {"page": 1}}]}
        found = clause_register.closest(document, "what is the penalty interest if the borrower pays late?")
        self.assertEqual(found[0]["number"], "8.1")
        self.assertEqual(clause_register.closest(document, "who signed it?"), [])


class PptWordingTests(unittest.TestCase):
    def test_ppt_is_understood_as_powerpoint(self):
        from audit_agent.agent import task_router
        for text in ("make a ppt of this agreement", "make ppt", "create a ppt"):
            self.assertEqual([s["format"] for s in task_router.deliverables(text)], ["pptx"], text)
        self.assertEqual([s["format"] for s in task_router.deliverables("give me word of this agreement")], ["docx"])
