"""Lessons are saved only after approval, stay in their engagement, and change the next clause table."""

import tempfile
import unittest
from pathlib import Path

from audit_agent.agent import learning
from audit_agent.tools import clause_register

DOC = {"sections": [{"text": "3. INTEREST AND FEES\n3.3 One-time arrangement fee: NPR 60,000, payable on disbursement.",
                     "source_location": {"page": 1}}]}


class LearningTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = learning.Lessons(Path(tmp.name) / "l.sqlite3")
        self.session = {}

    def say(self, text, engagement="e1", org="o1"):
        return learning.handle(self.store, text, org_id=org, engagement_id=engagement, user_id="u",
                               session=self.session, documents=[("loan.pdf", DOC)])

    def table(self, prompt="", engagement="e1", org="o1"):
        return clause_register.register(DOC, prompt, self.store.applied_to_tables(org, engagement))

    def test_nothing_applies_until_approved(self):
        self.assertIn("approve", self.say("From now on always use columns Clause No, Heading and Remarks"))
        self.assertIn("Amounts and rates", self.table()["columns"])
        self.assertIn("Saved", self.say("approve"))
        self.assertEqual(self.table()["columns"], ["Clause No", "Heading", "Remarks"])

    def test_columns_asked_for_now_beat_the_saved_ones(self):
        self.say("Always use columns Clause No and Heading")
        self.say("yes")
        self.assertEqual(self.table("in excel with columns Heading and Amount")["columns"], ["Heading", "Amount"])

    def test_rejected_or_ignored_proposals_are_not_applied(self):
        self.say("Always use columns Clause No")
        self.say("reject")
        self.say("Always use columns Heading")
        self.assertIsNone(self.say("summarise this agreement"))
        self.assertIsNone(self.say("approve"))  # no longer straight after the proposal
        self.assertIsNone(self.store.applied_to_tables("o1", "e1")["columns"])

    def test_category_correction_applies_and_can_be_forgotten(self):
        reply = self.say("Categorise clause 3.3 as Arrangement charges")
        self.assertIn("one-time arrangement fee", reply)
        self.say("approve")
        result = self.table()
        row = next(r for r in result["rows"] if r[0] == "3.3")
        self.assertEqual((row[2], result["applied"]), ("Arrangement charges", [1]))
        self.assertIn("#1", self.say("what have you learned?"))
        self.say("forget lesson 1")
        self.assertEqual(self.table()["applied"], [])

    def test_lessons_stay_in_their_engagement_unless_asked(self):
        self.say("Always use columns Heading")
        self.say("approve")
        self.assertIsNone(self.store.applied_to_tables("o1", "e2")["columns"])
        self.say("Always use columns Heading for all engagements")
        self.say("approve")
        self.assertIsNotNone(self.store.applied_to_tables("o1", "e2")["columns"])
        self.assertIsNone(self.store.applied_to_tables("o2", "e2")["columns"])

    def test_questions_and_ordinary_requests_are_not_lessons(self):
        for text in ("Is clause 3.3 a fee?", "clause 3.3 is unclear to me", "Give me excel with columns Heading",
                     "what does clause 3.3 say", "yes"):
            self.assertIsNone(self.say(text), text)


if __name__ == "__main__":
    unittest.main()
