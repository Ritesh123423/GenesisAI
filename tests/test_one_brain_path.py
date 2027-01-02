"""Every question to a model takes one way. Without tools the gateway chooses who answers: a provider the user switched on may get a question
that belongs to no engagement and no uploaded file, and everything else stays with the local model. With tools the call stays here and is written
down all the same."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from test_planner import PAGE  # noqa: E402

from audit_agent.agent import answering, retrieval  # noqa: E402
from audit_agent.agent.loop import AuditAgent  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient, OllamaError  # noqa: E402
from audit_agent.genesis import gateway  # noqa: E402

ROWS = ("Invoice | Party | Amount\nINV-7 | Meher Textiles | 45,000", "INV-7\tMeher Textiles\t45000", "Meher Textiles owes 45,000 since 12-04-2025")
TOOL = [{"type": "function", "function": {"name": "look", "description": "x", "parameters": {"type": "object", "properties": {}}}}]


class Outside(gateway.Provider):
    """A provider that is not on this computer. It keeps what it was sent."""

    name = "outside"

    def __init__(self):
        self.got = []

    def reachable(self):
        return True, ""

    def models(self):
        return [{"provider": self.name, "model": "far-70b", "size_gb": 0, "parameters": "70B", "local": False}]

    def chat(self, model, messages, *, timeout, json_mode, options):
        self.got.append(messages)
        return "from outside", {"prompt_tokens": 5, "output_tokens": 3}


class Paths(unittest.TestCase):
    allowed = True

    def setUp(self):
        self.outside, self.here = Outside(), []
        self.home = Path(tempfile.mkdtemp())
        policy = gateway.Policy({"outside": self.allowed}, {"outside": True})
        policy.save(self.home / "model_policy.json")
        for patch in (mock.patch.object(gateway, "_send", side_effect=self.ollama), mock.patch.object(gateway, "default_providers", lambda: [gateway.OllamaProvider(), self.outside]),
                      mock.patch.object(gateway._local, "policy", self.home / "model_policy.json")):
            patch.start()
            self.addCleanup(patch.stop)

    def ollama(self, url, body=None, headers=None, timeout=5):
        if body is None:
            return json.dumps({"models": [{"name": gateway.DEFAULT_MODEL}] if url.endswith("tags") else []})
        self.here.append(body)
        return json.dumps({"message": {"content": "from here"}, "prompt_eval_count": 9, "eval_count": 2, "done_reason": "stop"})

    def lines(self):
        path = self.home / "model_usage.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def ask(self, *said, client=None, **more):
        client = client or OllamaClient()
        return client.chat([{"role": "user", "content": s} for s in said], **more), client


class WhoAnswers(Paths):
    def test_a_question_without_file_content_reaches_the_provider_the_user_switched_on(self):
        answer, client = self.ask("What does substantive testing mean?")
        self.assertEqual((answer["message"]["content"], client.answered_by, self.here), ("from outside", "outside", []))

    def test_rows_of_a_table_stay_here(self):
        for rows in ROWS:
            answer, client = self.ask(f"Which of these looks odd?\n{rows}")
            self.assertEqual((answer["message"]["content"], client.answered_by), ("from here", "ollama"), rows)
        answer, _ = self.ask(ROWS[0], "and what does it mean?")          # also when they came earlier in the conversation
        self.assertEqual((answer["message"]["content"], self.outside.got), ("from here", []))

    def test_what_a_caller_calls_confidential_stays_here_whatever_it_looks_like(self):
        policy = gateway.Policy({"outside": True}, {"outside": True}, {"outside": ["", "e1"]})        # not even with the engagement approved
        policy.save(self.home / "model_policy.json")
        answer, _ = self.ask("The lessee pays all taxes on the premises.", confidential=True)
        client = OllamaClient()
        client.confidential, client.engagement_id = True, "e1"
        again, _ = self.ask("The lessee pays all taxes on the premises.", client=client)
        self.assertEqual((answer["message"]["content"], again["message"]["content"], self.outside.got), ("from here", "from here", []))

    def test_an_engagement_or_an_uploaded_file_keeps_every_question_here(self):
        """A figure and a name in a sentence look like no row of a table, and are the client's all the same."""
        said = "Director Rakesh Bhandari took a loan of 4,50,000, is that allowed?"
        policy = gateway.Policy({"outside": True}, {"outside": True}, {"outside": ["e1"]})            # not even with the engagement approved
        policy.save(self.home / "model_policy.json")
        in_engagement, with_file = OllamaClient(), OllamaClient()
        in_engagement.engagement_id, with_file.files = "e1", lambda: True
        for client in (in_engagement, with_file):
            for asked in (None, False):                  # a caller who calls it harmless changes nothing
                answer, _ = self.ask(said, client=client, confidential=asked)
                self.assertEqual((answer["message"]["content"], client.answered_by, self.outside.got), ("from here", "ollama", []))

    def test_the_agent_knows_of_the_files_in_its_folder(self):
        folder = self.home / "work"
        folder.mkdir()
        agent = AuditAgent(workspace_dir=folder, trail_path=self.home / "trail.jsonl", on_step=lambda _: None)
        self.assertFalse(agent.client.files())
        (folder / "ledger.csv").write_text("Party,Amount\n", encoding="utf-8")
        self.assertTrue(agent.client.files())

    def test_names_and_numbers_that_identify_someone_are_covered(self):
        self.ask("Is Meher Textiles Pvt Ltd with PAN ABCPM1234K a related party?")
        sent = json.dumps(self.outside.got)
        self.assertNotIn("Meher", sent)
        self.assertNotIn("ABCPM1234K", sent)

    def test_the_programs_own_long_instruction_goes_along_unchanged(self):
        own = "You are an audit assistant. " * 100
        client = OllamaClient()
        messages = [{"role": "system", "content": own}, {"role": "user", "content": "What is materiality?"}]
        client.instruction = own
        self.assertEqual(client.chat(messages)["provider"], "outside")
        self.assertEqual(self.outside.got[0][0]["content"], own)
        client.instruction = ""                          # a long text nobody vouches for is taken for a file
        self.assertEqual(client.chat(messages)["provider"], "ollama")

    def test_a_call_with_tools_stays_here_and_is_written_down(self):
        answer, _ = self.ask("What does substantive testing mean?", tools=TOOL)
        self.assertEqual((answer["message"]["content"], self.outside.got), ("from here", []))
        line = self.lines()[-1]
        self.assertEqual((line["role"], line["local"], line["outcome"], line["prompt_tokens"], line["output_tokens"]), ("tools", True, "ok", 9, 2))

    def test_every_call_leaves_one_line_and_never_what_was_said(self):
        self.ask("What does substantive testing mean?")
        self.ask(ROWS[0])
        self.ask("What does substantive testing mean?", tools=TOOL)
        gateway.chat_local({"model": gateway.DEFAULT_MODEL, "messages": [{"role": "user", "content": "write a program"}]})
        lines = self.lines()
        self.assertEqual([(x["provider"], x["role"], x["outcome"]) for x in lines], [("outside", "chat", "ok"), ("outside", "chat", "not_permitted"), ("ollama", "chat", "ok"), ("ollama", "tools", "ok"), ("ollama", "code", "ok")])
        self.assertEqual(len(self.outside.got), 1)       # the rows were refused before anything was sent
        for word in ("substantive", "Meher", "45,000", "program", "outside from"):
            self.assertNotIn(word, json.dumps(lines))

    def test_a_failed_call_with_tools_is_written_down_too(self):
        with mock.patch.object(gateway, "_send", side_effect=TimeoutError("slow")), self.assertRaises(OllamaError) as caught:
            self.ask("hello", tools=TOOL)
        self.assertEqual((caught.exception.category, self.lines()[-1]["outcome"]), ("timeout", "TimeoutError"))

    def test_passages_of_a_document_stay_here(self):
        """The text of a contract has no rows, and is the client's all the same."""
        client = OllamaClient()
        client.confidential = True                       # as every conversation with a file has it
        with self.assertRaises(OllamaError):             # "from here" is no structured answer
            answering.DocumentAnswerer(client)._ask([retrieval.Item("term", "Term", None)], [], "What is the notice period?")
        self.assertEqual((len(self.here) > 0, self.outside.got), (True, []))


class SwitchedOff(Paths):
    allowed = False

    def test_without_the_users_word_nothing_goes_out(self):
        answer, _ = self.ask("What does substantive testing mean?")
        self.assertEqual((answer["message"]["content"], self.outside.got), ("from here", []))


class ThroughTheWholeChat(Paths, base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        base.PhaseAServer.setUpClass.__func__(cls)

    def turn_of(self, prompt, files=(), session=None):
        status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt + PAGE, "evidence_ids": [self.ids[f] for f in files], "session_id": session})
        self.assertEqual(status, 200)
        return [json.loads(b.split("\n")[1][6:]) for b in data.decode().split("\n\n") if b.startswith("event: ")][-1]

    def test_nothing_said_in_an_engagement_goes_out(self):
        """Every conversation belongs to an engagement, so the local model answers it, a plain question as well."""
        for words in ("What is the difference between a test of controls and a substantive test?", "Director Rakesh Bhandari took a loan of 4,50,000, is that allowed?"):
            final = self.turn_of(words)
            self.assertIn("from here", final["content"])
            self.assertNotIn("the external provider you switched on", final["content"])
        self.assertEqual(self.outside.got, [])
        self.assertEqual([b for b in self.here if b.get("tools")], [])

    def test_a_question_about_a_file_stays_here(self):
        name = next(iter(self.ids))
        self.turn_of("What do you make of this?", [name])
        self.turn_of("Explain in your own words what this document is about", [name])
        self.assertEqual(self.outside.got, [])


if __name__ == "__main__":
    unittest.main()
