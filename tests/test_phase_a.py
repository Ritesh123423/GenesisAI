"""Smoke checks for document intelligence and the assistant event contract.

A temporary server, synthetic files and a scripted model that quotes the
passages it is given. With ``GENESIS_WRITE_FIXTURES=1`` the responses are also
saved under ``tests/fixtures/`` for the interface work.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import tempfile
import textwrap
import threading
import unittest
import urllib.error
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from openpyxl import Workbook

from audit_agent.agent import answering, context_budget, events, retrieval, task_router
from audit_agent.agent.ollama_client import OllamaClient, OllamaError
from audit_agent.tools.format_detection import detect_format
from audit_agent.web.server import WebAppState, make_handler

FIXTURES = Path(__file__).resolve().parent / "fixtures"
FILLER = ("The Service Provider shall perform the services with reasonable skill and care, keep adequate records "
          "and cooperate with the Client in the ordinary course of business. ")


def text_pdf(clauses: list[str], filler: int = 0) -> bytes:
    lines: list[str] = []
    for index, clause in enumerate(clauses):
        lines += textwrap.wrap(clause, 92) + [""]
        for extra in range(filler if index else 0):
            lines += textwrap.wrap(f"{index}.{extra + 1} {FILLER}", 92) + [""]
    pages = [lines[i:i + 56] for i in range(0, len(lines), 56)]
    objects = ["<< /Type /Catalog /Pages 2 0 R >>", "", "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for page in pages:
        escaped = [line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") for line in page]
        stream = "\n".join(["BT /F1 10 Tf 50 790 Td 13 TL"] + [f"({line}) Tj T*" for line in escaped] + ["ET"])
        number = len(objects) + 1
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream")
        objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
                       f"/Resources << /Font << /F1 3 0 R >> >> /Contents {number} 0 R >>")
        kids.append(f"{len(objects)} 0 R")
    objects[1] = f"<< /Type /Pages /Kids [{' '.join(kids)}] /Count {len(kids)} >>"
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n{body}\nendobj\n".encode("latin-1"))
    start = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n".encode())
    return out.getvalue()


def clauses(provider: str, client: str, fee: str, months: int) -> list[str]:
    return ["SERVICE AGREEMENT",
            f"This Service Agreement is made between {provider} and {client}.",
            "1. Effective Date. This Agreement takes effect on 1 March 2026.",
            f"2. Term. The Agreement continues for a duration of {months} months from the Effective Date.",
            f"3. Fees. The Client shall pay a monthly fee of INR {fee} exclusive of GST.",
            "4. Payment Terms. Each invoice is payable within 15 days of receipt by bank transfer.",
            "5. Confidentiality. Each party shall keep information confidential for five years after termination.",
            "6. Termination. Either party may terminate with 60 days written notice.",
            "7. Dispute Resolution. Any dispute shall be referred to arbitration seated in Pokhara."]


ALPHA = clauses("Northwind Facility Services Private Limited", "Bluepeak Analytics LLP", "1,85,000", 24)
BETA = clauses("Harbour Support Private Limited", "Cedar Retail LLP", "92,500", 12)
# Facts that must reach the model for the first agreement.
FACTS = ["Northwind", "Bluepeak", "1 March 2026", "24 months", "1,85,000", "within 15 days", "five years",
         "arbitration"]


def table_bytes(rows: int = 6) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Ledger"
    sheet.append(["Date", "Reference", "Narration", "Amount"])
    for i in range(1, rows + 1):
        sheet.append([f"2026-07-{i:02d}", f"UTR{i:06d}", "Supplier payment", 1000 + i])
    stream = io.BytesIO()
    book.save(stream)
    return stream.getvalue()


def quoting_model(client, messages, tools=None, temperature=0.1, max_tokens=None, response_format=None, **_):
    """A faithful stand-in: it answers each item with a sentence from the passages given."""
    if response_format is None:
        return {"message": {"role": "assistant", "content": "The ledger sheet lists a Reference column."}}
    prompt = messages[-1]["content"]
    passages = re.findall(r"^\[(S\d+)[^\]]*\] (.*)$", prompt, re.M)
    labels = response_format["properties"]["items"]["items"]["properties"]["item"]["enum"]
    entries = []
    for label in labels:
        item = next((i for i in retrieval.ITEMS.values() if i.label.lower() == label), None)
        hit = next(((sid, text) for sid, text in passages
                    if item is None or re.search(item.pattern, text, re.I)), None)
        entries.append({"item": label, "found": bool(hit), "value": hit[1][:150] if hit else "",
                        "source_id": hit[0] if hit else "", "quote": hit[1][:300] if hit else ""})
    return {"message": {"role": "assistant", "content": json.dumps({"items": entries})}}


class PhaseAServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="genesis-phase-a-"))
        cls.state = WebAppState(workspace_dir=str(cls.tmp / "ws"), output_dir=str(cls.tmp / "out"))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.state))
        cls.server.daemon_threads = True
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.tokens = {role: cls.login(email, password) for role, email, password in (
            ("auditor", "auditor@genesisai.local", "Auditor@1234"),
            ("admin", "admin@genesisai.local", "Admin@1234"),
            ("client", "client.acme@acme.local", "Client@1234"))}
        rows = cls.call("GET", "/api/engagements")[1]["engagements"]
        cls.engagement = next(e["id"] for e in rows if "Cash" in e["name"])
        cls.other = next(e["id"] for e in rows if e["id"] != cls.engagement)
        cls.ids = {name: cls.upload(name, data) for name, data in (
            ("service_agreement_alpha.pdf", text_pdf(ALPHA, 14)),
            ("service_agreement_beta.pdf", text_pdf(BETA)),
            ("ledger.xlsx", table_bytes()),
            ("statement.xlsx", table_bytes(7)),
            ("broken.pdf", b"%PDF-1.4 this is not really a document"),
            ("misnamed.csv", text_pdf(BETA)),
        )}

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    @classmethod
    def raw(cls, method, path, body=None, token="auditor"):
        connection = HTTPConnection("127.0.0.1", cls.server.server_address[1], timeout=60)
        headers = {"Content-Type": "application/json"}
        session = getattr(cls, "tokens", {}).get(token)
        if session:
            headers["Cookie"] = session
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        data = response.read()
        found = (response.status, dict(response.getheaders()), data)
        connection.close()
        return found

    @classmethod
    def call(cls, method, path, body=None, token="auditor"):
        status, _, data = cls.raw(method, path, body, token)
        return status, json.loads(data.decode() or "{}")

    @classmethod
    def login(cls, email, password):
        headers = cls.raw("POST", "/api/auth/login", {"email": email, "password": password}, token=None)[1]
        return headers["Set-Cookie"].split(";")[0]

    @classmethod
    def upload(cls, name, data):
        status, payload = cls.call("POST", "/api/evidence/upload", {
            "engagement_id": cls.engagement, "filename": name,
            "content_base64": base64.b64encode(data).decode()})
        assert status in (200, 201), (name, status, payload)
        if name == "misnamed.csv":
            cls.upload_response = payload
        return payload["evidence"]["id"]

    def fixture(self, relative, content):
        if os.environ.get("GENESIS_WRITE_FIXTURES") != "1":
            return
        path = FIXTURES / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else json.dumps(content, indent=1, ensure_ascii=False) + "\n"
        path.write_text(text.replace(str(self.tmp.resolve()), "<local>").replace(str(self.tmp), "<local>"),
                        encoding="utf-8")

    def turn(self, name, prompt, files, model=quoting_model, **body):
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=model) as chat:
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.ids[f] for f in files], **body})
        self.assertEqual(status, 200, data)
        stream = data.decode()
        parsed = [(block.split("\n")[0][7:], json.loads(block.split("\n")[1][6:]))
                  for block in stream.split("\n\n") if block.startswith("event: ")]
        for event, payload in parsed:
            self.assertEqual(events.validate_event(event, payload), [], (name, event))
        self.assertEqual(sum(event in events.TERMINAL_EVENTS for event, _ in parsed), 1, name)
        self.assertEqual([p["seq"] for _, p in parsed], list(range(1, len(parsed) + 1)), name)
        self.fixture(f"events/{name}.sse", stream)
        return parsed, chat


class TestDocumentApi(PhaseAServer):
    def path(self, suffix=""):
        return f"/api/engagements/{self.engagement}/documents{suffix}"

    def test_upload_reports_the_real_format(self):
        found = self.upload_response["evidence"]["format"]
        self.assertEqual((found["declared"], found["detected"], found["matches_extension"]), (".csv", ".pdf", False))
        self.fixture("api/upload.json", self.upload_response)

    def test_index_inventory_detail_search(self):
        status, indexed = self.call("POST", self.path("/index"), {"evidence_ids": list(self.ids.values())})
        self.assertEqual(status, 200, indexed)
        outcome = {row["filename"]: row["status"] for row in indexed["documents"]}
        self.assertEqual(outcome["broken.pdf"], "failed")
        self.assertEqual(outcome["service_agreement_alpha.pdf"], "indexed")
        self.fixture("api/index.json", indexed)

        status, inventory = self.call("GET", self.path())
        rows = {row["filename"]: row for row in inventory["documents"]}
        self.assertTrue(rows["service_agreement_alpha.pdf"]["indexed"])
        self.assertGreater(rows["service_agreement_alpha.pdf"]["pages"], 3)
        self.assertEqual(rows["misnamed.csv"]["format"]["effective"], ".pdf")
        self.assertGreater(rows["misnamed.csv"]["passages"], 3)
        self.fixture("api/inventory.json", inventory)

        status, detail = self.call("GET", self.path("/" + self.ids["service_agreement_beta.pdf"]))
        self.assertEqual((status, detail["contract_version"]), (200, "1.0"))
        found = {c["field_name"]: c for c in detail["clause_candidates"]}
        self.assertEqual(found["clause_fee"]["normalized_value"], "INR 92,500")
        self.assertEqual(found["clause_effective_date"]["normalized_value"], "1 March 2026")
        self.assertTrue(all(c["review_required"] for c in found.values()))
        self.fixture("api/extraction_detail.json", detail)

        status, search = self.call("GET", self.path("/search?q=arbitration"))
        self.assertEqual(status, 200, search)
        self.assertTrue(all("arbitration" in r["text"].lower() and r["page"] for r in search["results"]))
        self.assertGreaterEqual(len({r["evidence_id"] for r in search["results"]}), 2)
        self.fixture("api/search.json", search)
        status, page = self.call("GET", self.path(f"/search?page=2&evidence_id={self.ids['service_agreement_alpha.pdf']}"))
        self.assertEqual({r["page"] for r in page["results"]}, {2})
        self.assertEqual(self.call("GET", self.path('/search?q="%29%20OR%20*'))[0], 200)

    def test_compare_is_deterministic_and_quoted(self):
        wanted = [self.ids["service_agreement_alpha.pdf"], self.ids["service_agreement_beta.pdf"]]
        status, result = self.call("POST", self.path("/compare"), {"evidence_ids": wanted})
        self.assertEqual((status, result["mode"]), (200, "deterministic"))
        rows = {row["key"]: row for row in result["items"]}
        self.assertEqual(rows["fee"]["comparison"], "different")
        self.assertEqual(rows["effective_date"]["comparison"], "same")
        self.assertTrue(all(cell["citation"]["quote"] for cell in rows["fee"]["entries"]))
        self.fixture("api/compare.json", result)
        self.assertEqual(self.call("POST", self.path("/compare"), {"evidence_ids": wanted[:1]})[0], 400)

    def test_download_returns_the_original(self):
        status, headers, data = self.raw("GET", self.path(f"/{self.ids['ledger.xlsx']}/download"))
        self.assertEqual((status, data[:2]), (200, b"PK"))
        self.assertIn("ledger.xlsx", headers.get("Content-Disposition", ""))

    def test_only_the_audit_team_of_this_engagement(self):
        target = self.ids["ledger.xlsx"]
        requests = [("GET", "", None), ("GET", f"/{target}", None), ("GET", f"/{target}/download", None),
                    ("GET", "/search?q=fee", None), ("POST", "/index", {}),
                    ("POST", "/compare", {"evidence_ids": [target, target]})]
        for method, suffix, body in requests:
            self.assertEqual(self.raw(method, self.path(suffix), body, token=None)[0], 401, suffix)
            self.assertEqual(self.raw(method, self.path(suffix), body, token="client")[0], 403, suffix)
        status, payload = self.call("GET", f"/api/engagements/{self.other}/documents/{target}", token="admin")
        self.assertEqual(status, 404, payload)
        status, payload = self.call("POST", f"/api/engagements/{self.other}/documents/compare",
                                    {"evidence_ids": [target, self.ids["broken.pdf"]]}, token="admin")
        self.assertEqual(status, 404, payload)


class TestAssistantEvents(PhaseAServer):
    def test_three_documents_are_each_represented(self):
        files = ["service_agreement_alpha.pdf", "service_agreement_beta.pdf", "broken.pdf"]
        parsed, chat = self.turn("verified_documents", "Identify the parties, effective date, duration, monthly fee, "
                                 "payment terms, confidentiality and dispute resolution in these agreements.", files)
        final = parsed[-1][1]
        self.assertEqual(parsed[-1][0], "final")
        self.assertEqual(final["status"], "PARTIAL")
        coverage = {row["filename"]: row["status"] for row in final["coverage"]["documents"]}
        self.assertEqual(set(coverage), set(files))
        self.assertEqual(coverage["broken.pdf"], "unreadable")
        self.assertEqual(final["answer"]["mode"], "verified_items")
        found = [item for item in final["answer"]["items"] if item["status"] == "found"]
        self.assertTrue(found)
        self.assertTrue(all(item["citations"][0]["quote"] and item["citations"][0]["page"] for item in found))
        self.assertIn("Not reviewed", final["content"])
        # All eight facts of the long agreement reach the model, within the window.
        sent = next(c for c in chat.call_args_list if "Northwind" in c.args[1][-1]["content"])
        for fact in FACTS:
            self.assertIn(fact, sent.args[1][-1]["content"], fact)
        self.assertLessEqual(sent.args[0].num_ctx, 8192)
        self.assertLessEqual(context_budget.estimate_request(sent.args[1]), sent.args[0].num_ctx)

    def test_invented_quotes_are_never_shown_as_found(self):
        def inventing(client, messages, **kwargs):
            labels = kwargs["response_format"]["properties"]["items"]["items"]["properties"]["item"]["enum"]
            return {"message": {"content": json.dumps({"items": [
                {"item": label, "found": True, "value": "INR 9,99,999", "source_id": "S1",
                 "quote": "The monthly fee is INR 9,99,999."} for label in labels]})}}

        parsed, _ = self.turn("invented_quote", "What is the monthly fee?", ["service_agreement_beta.pdf"],
                              model=inventing)
        final = parsed[-1][1]
        self.assertEqual([i["status"] for i in final["answer"]["items"]], ["needs_review"])
        self.assertIsNone(final["answer"]["items"][0]["value"])
        self.assertNotIn("9,99,999", final["content"])

    def test_page_question_and_follow_up(self):
        parsed, chat = self.turn("page_question", "What does page 2 say about the services?",
                                 ["service_agreement_alpha.pdf"])
        row = parsed[-1][1]["coverage"]["documents"][0]
        self.assertEqual((row["reason_code"], row["pages_reviewed"]), ("location_requested", [2]))
        parsed, _ = self.turn("fee_question", "What is the monthly fee?", ["service_agreement_alpha.pdf"])
        session = parsed[0][1]["session_id"]
        parsed, chat = self.turn("follow_up", "And in the other one?", ["service_agreement_beta.pdf"],
                                 session_id=session)
        self.assertEqual([i["key"] for i in parsed[-1][1]["answer"]["items"]], ["fee"])
        self.assertIn("92,500", parsed[-1][1]["content"])

    def test_table_inspection_and_tool_results(self):
        parsed, _ = self.turn("table_inspection", "Inspect this workbook.", ["ledger.xlsx"])
        result = next(p for n, p in parsed if n == "tool_result")
        self.assertTrue(result["preview"]["data"]["tables"])
        self.assertEqual(parsed[-1][1]["answer"]["mode"], "free_text_checked")

    def test_general_route_tool_result_has_preview(self):
        replies = [{"message": {"content": "", "tool_calls": [{"function": {
            "name": "parse_tabular_file", "arguments": {"path": ""}}}]}}, {"message": {"content": "Done."}}]

        def tool_user(client, messages, **kwargs):
            reply = replies.pop(0)
            for call in reply["message"].get("tool_calls", []):
                call["function"]["arguments"] = {"path": self.ids["ledger.xlsx"] + ".xlsx", "dataset_name": "ledger"}
            return reply

        parsed, _ = self.turn("general_tool_use", "Process the ledger entries", ["ledger.xlsx"], model=tool_user)
        result = next(p for n, p in parsed if n == "tool_result")
        self.assertTrue(result["preview"]["data"])
        self.assertTrue(result["arguments"])
        session = parsed[0][1]["session_id"]
        status, replay = self.call("GET", f"/api/engagements/{self.engagement}/assistant/sessions/{session}")
        replayed = [e for e in replay["events"] if e["event"] == "tool_result"]
        self.assertEqual(replayed[0]["data"]["preview"], result["preview"])
        self.fixture("api/session_replay.json", replay)

    def test_reconciliation_unsupported_override_and_failures(self):
        parsed, chat = self.turn("reconciliation", "Perform bank/book reconciliation.", ["ledger.xlsx", "statement.xlsx"])
        self.assertTrue(all(p["preview"] for n, p in parsed if n == "tool_result"))
        self.assertEqual(chat.call_count, 0)
        parsed, _ = self.turn("unsupported_output", "Map the invoices to ledger accounts", ["statement.xlsx"])
        self.assertEqual(parsed[-1][1]["status"], "UNSUPPORTED")
        parsed, _ = self.turn("file_request", "Clean this statement and prepare a proper Excel workbook", ["statement.xlsx"])
        final = parsed[-1][1]
        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual([a["status"] for a in final["artifacts"]], ["READY"])
        parsed, _ = self.turn("capability_override", "What is the monthly fee?", ["service_agreement_beta.pdf"],
                              task_mode="reconciliation")
        self.assertTrue(parsed[0][1]["capability"]["overridden"])

        def offline(client, messages, **kwargs):
            raise OllamaError("down", "unavailable")

        parsed, _ = self.turn("model_unavailable", "Who are the parties?", ["service_agreement_beta.pdf"], model=offline)
        self.assertEqual((parsed[-1][0], parsed[-1][1]["code"], parsed[-1][1]["retryable"]),
                         ("error", "unavailable", True))

    def test_preferences_do_not_change_the_task(self):
        suffix = "\n\n[Response preferences: Focus on profiling, duplicates, outliers and Benford analysis.]"
        parsed, _ = self.turn("preferences", "What is the monthly fee?" + suffix, ["service_agreement_beta.pdf"],
                              preferences={"style": "concise"})
        self.assertEqual(parsed[0][1]["plan"]["action"], "extract")


class TestComponents(unittest.TestCase):
    def test_every_request_refuses_truncation_and_overflow_is_reported(self):
        client = OllamaClient(base_url="http://127.0.0.1:9")
        sent = {}

        def reply(request, timeout=None):
            sent.update(json.loads(request.data))
            return io.BytesIO(json.dumps({"message": {"content": "ok"}, "prompt_eval_count": 10,
                                          "eval_count": 2}).encode())

        with mock.patch("urllib.request.urlopen", side_effect=reply):
            client.chat([{"role": "user", "content": "hello"}])
        self.assertIs(sent["truncate"], False)
        self.assertLess(sent["options"]["num_predict"], sent["options"]["num_ctx"])
        refusal = urllib.error.HTTPError("u", 400, "bad", {}, io.BytesIO(
            b'{"error":"request (7718 tokens) exceeds the available context size (4096 tokens)"}'))
        with mock.patch("urllib.request.urlopen", side_effect=refusal), self.assertRaises(OllamaError) as caught:
            client.chat([{"role": "user", "content": "hello"}])
        self.assertEqual((caught.exception.category, caught.exception.prompt_tokens), ("context_exceeded", 7718))
        with mock.patch("urllib.request.urlopen", side_effect=reply), self.assertRaises(OllamaError) as silent:
            client.chat([{"role": "user", "content": "x " * 60000}])
        self.assertEqual(silent.exception.category, "context_exceeded")

    def test_overflow_is_retried_once_with_less(self):
        calls = []

        class Client:
            num_ctx = 4096

            def chat(self, messages, tools=None):
                calls.append(context_budget.estimate_request(messages, tools))
                if len(calls) == 1:
                    raise OllamaError("too big", "context_exceeded", prompt_tokens=6000)
                return {"message": {"content": "ok"}}

        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "word line\n" * 4000}]
        _, report = context_budget.budgeted_chat(Client(), messages)
        self.assertTrue(report["retried_after_overflow"])
        self.assertLess(calls[1], calls[0])
        self.assertEqual(len(messages[1]["content"]), 40000)

    def test_replay_fills_old_tool_results(self):
        old = [{"event": "tool_start", "data": {"step": 1, "tool": "read_pdf", "arguments": {"path": "a.pdf"}}},
               {"event": "tool_result", "data": {"step": 1, "tool": "read_pdf", "ok": True, "data": {"pages": 2}}},
               {"event": "tool_result", "data": {"step": 2, "tool": "x", "ok": False, "error": "boom"}}]
        fixed = events.normalise_events(old)
        self.assertEqual(fixed[1]["data"]["preview"], {"data": {"pages": 2}})
        self.assertEqual(fixed[1]["data"]["arguments"], {"path": "a.pdf"})
        self.assertEqual(fixed[2]["data"]["preview"], {"error": "boom"})
        self.assertEqual(events.tool_result(1, "t", {}, {"ok": True, "data": {}})["preview"]["data"],
                         events.EMPTY_RESULT)

    def test_format_detection(self):
        with tempfile.TemporaryDirectory() as folder:
            for name, data, expected in (("a.pdf", text_pdf(BETA), ".pdf"), ("a.xlsx", table_bytes(), ".xlsx"),
                                         ("a.csv", b"a,b\n1,2\n", ".csv"), ("a.json", b'[{"a":1}]', ".json"),
                                         ("a.png", b"\x89PNG\r\n\x1a\nxxxx", ".png"),
                                         ("a.docx", b"PK\x03\x04broken", "corrupt"), ("a.pdf", b"", "empty")):
                path = Path(folder) / name
                path.write_bytes(data)
                self.assertEqual(detect_format(path)["detected"], expected, (name, expected))

    def test_figure_check(self):
        retrieved = [{"evidence_id": "e", "filename": "f.xlsx", "tables": [{
            "source_location": {"sheet": "S"}, "rows": [{"source_row": 2, "values_by_header_order": ["1,000.50"]}]}]}]
        verified, unverified = answering.check_figures("1. The amount is 1000.50 and 77,000.", retrieved)
        self.assertEqual([c["figure"] for c in verified], ["1000.50"])
        self.assertEqual([c["figure"] for c in unverified], ["77,000"])


class TestRouting(unittest.TestCase):
    CASES = json.loads((FIXTURES / "routing_cases.json").read_text(encoding="utf-8"))

    def test_routing_prompts_with_and_without_preference_text(self):
        suffix = ("\n\n[Response preferences: Focus on profiling, duplicates, outliers and Benford analysis. Use "
                  "the deterministic reconciliation tools. Engagement context: Cash & Bank Reconciliation Audit.]")
        self.assertGreaterEqual(len(self.CASES), 43)
        for prompt, capability, expected in self.CASES:
            for text in (prompt, prompt + suffix):
                self.assertEqual(task_router.plan(text, capability, True).task_mode, expected, (capability, text))


if __name__ == "__main__":
    unittest.main()
