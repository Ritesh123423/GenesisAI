"""Regression tests for the confirmed chat-workpaper failures. Synthetic data only; the model is stubbed to fail if called.

Confirmed causes (see GENESISAI_REPORT.md): the running server was an old process; the bank workpaper writer took minutes on
real-size input with no sign of life; a bare "prepare the workpaper" produced per-file data workpapers instead of the
reconciliation; several natural requests never reached the reconciliation; the chat count of confirmed matches stopped at 100.
"""

import datetime
import io
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from audit_agent.agent import data_tools, task_router  # noqa: E402
from audit_agent.web import build_info  # noqa: E402

BOOK = pb.BOOK
BANK = pb.BANK


def big(rows):
    book = [[datetime.date(2025, 4, 1 + i % 28), f"CHQ{100000 + i}", f"Payment {i}", 1000 + 7 * i] for i in range(rows)]
    bank = [[datetime.date(2025, 4, 1 + i % 28), f"CHQ{100000 + i}", f"Cheque {100000 + i}", 1000 + 7 * i] for i in range(rows)]
    return book, bank


class WorkpaperChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tables = {}
        book, bank = big(250)
        for name, header, rows in (("bank_book.xlsx", ["Date", "Cheque No", "Narration", "Amount"], BOOK),
                                   ("bank_statement.xlsx", ["Date", "Reference", "Description", "Amount"], BANK),
                                   ("large_book.xlsx", ["Date", "Cheque No", "Narration", "Amount"], book),
                                   ("large_statement.xlsx", ["Date", "Reference", "Description", "Amount"], bank),
                                   ("ledger_a.xlsx", ["Date", "Cheque No", "Narration", "Amount"], BOOK),
                                   ("ledger_b.xlsx", ["Date", "Reference", "Description", "Amount"], BANK)):
            cls.tables[name] = cls.upload(name, pb.workbook_bytes(header, rows))

    def ask(self, prompt, files, session_id=None):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.tables[f] for f in files], **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        return found, found[-1][1]

    def download(self, artifact):
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, headers.get("Content-Type")), (200, artifact["mime_type"]))
        self.assertEqual(len(body), artifact["size_bytes"])
        return body

    def test_every_way_of_asking_returns_the_reconciliation_workpaper(self):
        for prompt in ("Reconcile the bank book with the bank statement and prepare the workpaper.",
                       "Prepare a bank reconciliation workpaper for these two files", "Please give me the reconciliation workpaper",
                       "Generate the bank reco workpaper", "Create the workpaper", "Prepare the workpaper in Excel",
                       "I need the Excel workpaper for the bank reconciliation", "Do the bank reco and give me the file"):
            _, final = self.ask(prompt, ["bank_book.xlsx", "bank_statement.xlsx"])
            files = final.get("artifacts") or []
            self.assertEqual([(a["file_type"], a["status"]) for a in files], [("xlsx", "READY")], prompt)
            self.assertEqual(files[0]["filename"], "bank_book_reconciliation_workpaper.xlsx", prompt)
            self.assertIn("Bank vs Books", load_workbook(io.BytesIO(self.download(files[0]))).sheetnames, prompt)

    def test_a_follow_up_workpaper_request_is_the_same_reconciliation(self):
        _, first = self.ask("Reconcile these two files", ["bank_book.xlsx", "bank_statement.xlsx"])
        for prompt in ("Now prepare the workpaper", "Give me the Excel file"):
            _, final = self.ask(prompt, ["bank_book.xlsx", "bank_statement.xlsx"], first["session_id"])
            self.assertEqual([a["filename"] for a in final["artifacts"]], ["bank_book_reconciliation_workpaper.xlsx"], prompt)

    def test_an_ambiguous_workpaper_request_asks_instead_of_guessing(self):
        _, final = self.ask("Create the workpaper", ["ledger_a.xlsx", "ledger_b.xlsx"])
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertEqual(final["clarification"]["field"], "workpaper_type")
        self.assertFalse(final.get("artifacts"))
        _, chosen = self.ask("the data one", ["ledger_a.xlsx", "ledger_b.xlsx"], final["session_id"])
        self.assertEqual({a["status"] for a in chosen["artifacts"]}, {"READY"})
        self.assertIn("not a reconciliation", chosen["content"])  # a data workpaper says what it is
        _, again = self.ask("Create the workpaper", ["ledger_a.xlsx", "ledger_b.xlsx"])
        _, recon = self.ask("bank reconciliation", ["ledger_a.xlsx", "ledger_b.xlsx"], again["session_id"])
        self.assertEqual(recon["status"], "NEEDS_INPUT")  # roles still unknown: it asks which file is the book, no file yet
        self.assertFalse(recon.get("artifacts"))

    def test_the_confirmed_match_count_is_not_capped_at_one_hundred(self):
        _, final = self.ask("Reconcile the bank book with the bank statement and prepare the workpaper.", ["large_book.xlsx", "large_statement.xlsx"])
        self.assertIn("250 confirmed matches", final["content"])
        self.assertEqual(final["artifacts"][0]["status"], "READY")

    def test_the_file_is_in_the_replayed_session_and_stays_in_its_engagement(self):
        found, final = self.ask("Prepare a bank reconciliation workpaper for these two files", ["bank_book.xlsx", "bank_statement.xlsx"])
        artifact = final["artifacts"][0]
        status, body = self.call("GET", f"/api/engagements/{self.engagement}/assistant/sessions/{final['session_id']}")
        replayed = [e["data"] for e in body["events"] if e["event"] == "tool_result" and e["data"].get("tool") == "create_file"]
        self.assertEqual(replayed[0]["preview"]["data"]["download_url"], artifact["download_url"])
        self.assertEqual(self.raw("GET", artifact["download_url"].replace(self.engagement, self.other))[0], 404)
        self.assertEqual(self.raw("GET", artifact["download_url"], token="client")[0], 403)
        self.assertEqual(self.raw("GET", artifact["download_url"], token=None)[0], 401)

    def test_the_server_reports_what_it_was_built_from(self):
        status, info = self.call("GET", "/api/server/status", token=None)  # no sign-in needed; no file names or paths are shown
        self.assertEqual(status, 200)
        self.assertTrue(info["features"]["artifact_delivery"] and info["features"]["data_engines"])
        self.assertIn("started_at", info)
        self.assertNotIn("changed_files", info)
        status, health = self.call("GET", "/api/health", token="admin")
        self.assertIn("changed_files", health["server"])

    def test_a_server_running_older_code_says_so(self):
        folder = Path(tempfile.mkdtemp(prefix="genesis-stale-"))
        (folder / "module.py").write_text("x = 1\n")
        future = time.time() + 120
        import os
        os.utime(folder / "module.py", (future, future))
        with mock.patch.object(build_info, "_PACKAGE", folder), mock.patch.dict(build_info._cache, {"at": None, "changed": []}):
            info = build_info.build_info(None)
        self.assertTrue(info["code_changed_since_start"])
        self.assertIn("Restart the server", info["notice"])
        self.assertFalse(info["features"]["artifact_delivery"])


class WriterSpeedAndProgressTests(unittest.TestCase):
    def test_the_bank_workpaper_does_not_build_a_style_object_per_cell(self):
        from audit_agent.tools import bank_reporter
        from audit_agent.tools.registry import AuditToolRegistry
        folder = Path(tempfile.mkdtemp(prefix="genesis-speed-"))
        book, bank = big(600)
        for name, header, rows in (("b.xlsx", ["Date", "Cheque No", "Narration", "Amount"], book), ("s.xlsx", ["Date", "Reference", "Description", "Amount"], bank)):
            (folder / name).write_bytes(pb.workbook_bytes(header, rows))
        registry = AuditToolRegistry(workspace_dir=folder, output_dir=folder / "out")
        for dataset, name in (("b", "b.xlsx"), ("s", "s.xlsx")):
            registry.execute("parse_tabular_file", {"path": name, "dataset_name": dataset})
        result = registry.execute("multi_pass_reconcile", {"left_dataset": "b", "right_dataset": "s", "export_excel": False})["data"]
        from openpyxl.styles import Font as RealFont
        with mock.patch("openpyxl.styles.Font", wraps=RealFont) as font:
            started = time.monotonic()
            made = bank_reporter.generate_bank_book_workpaper(title="Speed", result=result, datasets=registry.datasets, output_dir=str(folder / "out"))
            elapsed = time.monotonic() - started
        self.assertLess(font.call_count, 6 * 600, "a Font per cell makes large workpapers take minutes")
        self.assertLess(elapsed, 60)
        book_sheet = load_workbook(made["excel_report"])["Bank vs Books"]
        formats = {c.number_format for row in book_sheet.iter_rows(min_row=3, max_row=6) for c in row}
        self.assertTrue(any("#,##0" in f for f in formats), formats)  # money formats survive the shared styles
        self.assertTrue(any("yy" in f.lower() for f in formats), formats)  # and date formats

    def test_a_slow_writer_keeps_the_stream_alive_and_a_failure_still_surfaces(self):
        class Stream:
            def __init__(self):
                self.events = []

            def publish(self, name, payload=None):
                self.events.append((name, payload))
        stream = Stream()
        target = Path(tempfile.mkdtemp()) / "x.bin"

        def slow(path):
            until = time.monotonic() + 20                # as long as three signs of life take, however slow the machine is
            while sum(name == "status" for name, _ in stream.events) < 3 and time.monotonic() < until:
                time.sleep(0.02)
            path.write_bytes(b"ok")
        data_tools._with_progress(stream, "x.bin", slow, every=0.1)(target)
        self.assertGreaterEqual(len([e for e in stream.events if e[0] == "status"]), 3)
        self.assertEqual(target.read_bytes(), b"ok")

        def broken(path):
            raise RuntimeError("writer exploded")
        with self.assertRaisesRegex(RuntimeError, "writer exploded"):
            data_tools._with_progress(Stream(), "x.bin", broken, every=0.1)(target)

    def test_routing_covers_the_phrases_that_never_reached_the_reconciliation(self):
        for prompt in ("I need the Excel workpaper for the bank reconciliation", "Do the bank reco and give me the file",
                       "Give me the bank reco workpaper"):
            self.assertEqual(task_router.plan(prompt, "auto", True).action, "reconcile", prompt)
        for prompt in ("Do you reconcile bank statements?", "What does the reconciliation column mean?", "Please do not reconcile, just inspect it"):
            self.assertNotEqual(task_router.plan(prompt, "auto", True).action, "reconcile", prompt)


if __name__ == "__main__":
    unittest.main()
