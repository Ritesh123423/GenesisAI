"""A follow-up about a workpaper changes that workpaper in place, without the model: its look, a figure, or a check that was left out.

The files are made up and written below; what a correction must lead to was worked out by hand (see BALANCE and PAYROLL)."""

import hashlib
import io
import json
import sys
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book, no_model  # noqa: E402

from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402
from audit_agent.genesis import gateway  # noqa: E402
from audit_agent.platform.artifacts import ArtifactError  # noqa: E402
from audit_agent.workpapers import corrections, looks, maker  # noqa: E402
from audit_agent.workpapers.corrections import Known  # noqa: E402

# Inventories were typed as 4,25,000: with 4,52,000 the assets add up to the 21,52,000 shown.
BALANCE = [["Sahyog Traders Pvt Ltd"], ["Balance Sheet as at 31 March 2026"], ["(Amount in Rs.)"], ["Particulars", "Note", "31 March 2026", "31 March 2025"], ["Equity and liabilities"],
           ["Share capital", 1, 1000000, 1000000], ["Reserves and surplus", 2, 852000, 700000], ["Trade payables", 3, 300000, 280000], ["Total", None, 2152000, 1980000], ["Assets"],
           ["Property, plant and equipment", 4, 1200000, 1100000], ["Inventories", 5, 425000, 400000], ["Trade receivables", 6, 350000, 330000], ["Cash and bank", 7, 150000, 150000], ["Total", None, 2152000, 1980000]]
# PF is 12% of the basic up to Rs 15,000 and ESI 0.75% of a gross up to Rs 21,000. Bharat's PF was typed as 1,260: 12% of 13,500 is 1,620, and only with that is his net pay right.
STAFF = [("Anita Menon", 15000, 5000, 1800, 150), ("Bharat Kulkarni", 13500, 4500, 1260, 135), ("Chitra Reddy", 12000, 4000, 1440, 120), ("Dinesh Bose", 11000, 5000, 1320, 120), ("Esha Nair", 10000, 6000, 1200, 120), ("Farhan Joshi", 14000, 6000, 1680, 150)]
PAYROLL = [["Sahyog Traders Pvt Ltd"], ["Salary register for March 2026"], ["Employee", "Basic", "HRA", "Gross Salary", "PF", "ESI", "Net Pay"],
           *[[name, basic, hra, basic + hra, pf, esi, basic + hra - (1620 if name.startswith("Bharat") else pf) - esi] for name, basic, hra, pf, esi in STAFF]]
FILES = {"balance_sheet.xlsx": book(BS=BALANCE), "payroll.xlsx": book(March=PAYROLL)}
BLUE, GREEN = corrections.COLOURS["blue"], corrections.COLOURS["green"]


def values(ws):
    return [[c.value for c in row] for row in ws.iter_rows()]


def row_of(ws, text):
    """The row of a sheet that starts with a text, as a user reads it off the workbook."""
    return next(row[0].row for row in ws.iter_rows() if str(row[0].value or "").startswith(text) and any(isinstance(c.value, (int, float)) for c in row))


def fills(ws):
    """The fill colours of the header rows of a sheet."""
    head = looks.roles(ws)["header"]
    return {str(c.fill.fgColor.rgb)[-6:] for r in head for c in ws[r] if c.value not in (None, "")}


# what the page adds to every message
PAGE = "\n\n[Response preferences: Act as an audit assistant. Answer clearly and completely, with figures stated explicitly. Engagement context: FY2026 Inventory & AP Review (FY 2026 Q3).]"


# a figure of the client is changed only with a reason and the evidence for it
GROUNDS = "typing mistake, count sheet SS-14"


class Conversation:
    """One chat with the model switched off: what was said, the last reply, and the workbook as it is now."""

    def __init__(self, test, first="check everything", files=tuple(FILES)):
        self.test, self.session = test, None
        self.ids = [test.upload(name, FILES[name]) for name in files]
        self.final = self.say(first, self.ids)
        test.assertEqual(self.final["status"], "COMPLETED", self.final["content"])
        self.id, self.url = self.final["artifacts"][0]["artifact_id"], self.final["artifacts"][0]["download_url"]
        self.first = self.book()

    def say(self, prompt, ids=()):
        # the program's three ways to the model: the assistant, the writer of workpapers, and the evidence gateway
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model) as talk, mock.patch.object(maker, "_ask", side_effect=no_model) as write, \
                mock.patch.object(gateway, "_post", side_effect=no_model) as post:
            status, _, body = self.test.raw("POST", f"/api/engagements/{self.test.engagement}/assistant/turn", {"prompt": prompt + PAGE, "evidence_ids": list(ids), "session_id": self.session})
        self.test.assertEqual(status, 200)
        self.test.assertEqual((talk.call_count, write.call_count, post.call_count), (0, 0, 0), f"the model was called for: {prompt}")
        self.final = [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]
        self.session = self.final["session_id"]
        for made in self.final.get("artifacts") or []:
            if hasattr(self, "id"):
                self.test.assertEqual(made["artifact_id"], self.id, "another file was made instead of changing the one there is")
        return self.final

    def correct(self, wording, grounds=GROUNDS):
        """A correction without its grounds leaves the workbook as it is and is asked about; the answer completes it."""
        held = self.data()
        final = self.say(wording)
        self.test.assertEqual(final["status"], "PARTIAL", final["content"])
        self.test.assertIn("only with a reason and the evidence", final["content"])
        self.test.assertEqual(final["content"].count("?"), 1, final["content"])
        self.test.assertEqual(self.data(), held, "the figure was changed without a reason or evidence")
        return self.say(grounds)

    def data(self):
        return self.test.raw("GET", self.url)[2]

    def book(self):
        return load_workbook(io.BytesIO(self.data()))

    def log(self):
        """The lines of the revision log as {heading: value}."""
        rows = values(self.book()["Revision log"])
        head = next(n for n, r in enumerate(rows) if r[0] == "No.")
        return [dict(zip(rows[head], r)) for r in rows[head + 1:] if r[0]]


class InTheChat(base.PhaseAServer):

    def test_ten_wordings_change_the_workbook_without_the_model(self):
        """Look, figure, missing check and limit, in plain, short, misspelt, Hinglish and Hindi wording. Each in a chat of its own."""
        def header(colour):
            return lambda b, chat: self.assertEqual({c for ws in b if ws.title != "Revision log" for c in fills(ws)}, {colour})

        def figure(sheet, name, new):
            return lambda b, chat: self.assertIn(new, [c.value for c in b[sheet][row_of(b[sheet], name)]])
        inventories = row_of(Conversation(self).first["Analytical review"], "Inventories")
        wordings = (
            ("make the header blue", "Header rows: fill colour", header(BLUE)),
            ("pls chnge haeder colur to green", "Header rows: fill colour", header(GREEN)),
            ("header ka rang neela kar do", "Header rows: fill colour", header(BLUE)),
            ("no decimals please", "Figures: number format", lambda b, chat: self.assertNotIn("0.00", b["Payroll"].cell(row_of(b["Payroll"], "Anita"), 2).number_format)),
            (f"figure in row {inventories} is wrong, should be 4,52,000", "Figure corrected: Inventories", figure("Analytical review", "Inventories", 452000)),
            (f"row {inventories} me galat amount hai, 4,52,000 hona chahiye", "Figure corrected: Inventories", figure("Analytical review", "Inventories", 452000)),
            ("Inventories should be 4,52,000 not 4,25,000", "Figure corrected: Inventories", figure("Analytical review", "Inventories", 452000)),
            ("Bharat's PF is typed wrong, it should be 1,620", "Figure corrected: Bharat Kulkarni", figure("Payroll", "Bharat", 1620)),
            ("भरत नहीं, पंक्ति %d का आंकड़ा गलत है, 4,52,000 होना चाहिए" % inventories, "Figure corrected: Inventories", figure("Analytical review", "Inventories", 452000)),
            ("you missed the TDS check", "Asked for, not done: TDS", lambda b, chat: self.assertIn("TDS", str(values(b["Not done and why"])))),
            ("TDS check reh gaya hai", "Asked for, not done: TDS", lambda b, chat: self.assertIn("TDS", str(values(b["Not done and why"])))),
            ("you missed the gratuity check", "Asked for, not done: Gratuity check", lambda b, chat: self.assertIn("Gratuity", str(values(b["Not done and why"])))),
            ("use 5% and Rs 10,000 instead", "Large change means", lambda b, chat: self.assertIn("Inventories: 400,000.00 to 425,000.00", str(values(b["Analytical review"])))),
        )
        for wording, what, holds in wordings:
            with self.subTest(wording):
                chat = Conversation(self)
                corrected = what.startswith("Figure corrected")
                chat.correct(wording) if corrected else chat.say(wording)
                line = next((x for x in chat.log() if str(x["What changed"]).startswith(what)), None)
                self.assertIsNotNone(line, chat.final["content"] + str(chat.log()))
                self.assertEqual(line["What you said"], f"{wording} … {GROUNDS}" if corrected else wording)
                self.assertTrue(str(line["When"]).startswith(datetime.now().strftime("%d/%m/%Y")), line)
                self.assertEqual(chat.final["status"], "PARTIAL" if "TDS" in wording or "gratuity" in wording else "COMPLETED", chat.final["content"])
                holds(chat.book(), chat)
                self.assertEqual(chat.book().sheetnames, [*chat.first.sheetnames, "Revision log"])

    def test_a_corrected_figure_runs_again_what_rests_on_it(self):
        chat = Conversation(self)
        wrong = "but its 4 lines add up to 2,125,000.00"
        self.assertIn(wrong, str(values(chat.first["Statement totals"])))
        chat.say("the header should be blue")
        before = chat.book()
        final = chat.correct("Inventories current year should be 4,52,000")
        self.assertEqual(final["status"], "COMPLETED")
        after = chat.book()
        row = after["Analytical review"][row_of(after["Analytical review"], "Inventories")]
        self.assertEqual([c.value for c in row if isinstance(c.value, (int, float))][:4], [400000, 452000, 52000, 13])   # 52,000 on 4,00,000 is 13%
        self.assertNotIn(wrong, str(values(after["Statement totals"])))         # 12,00,000 + 4,52,000 + 3,50,000 + 1,50,000 = 21,52,000
        self.assertIn("gone" if "gone" in final["content"] else "no longer a matter", final["content"])
        for name in ("Payroll", "Arithmetic checks"):                             # nothing of these rests on the balance sheet
            self.assertEqual(values(after[name]), values(before[name]), name)
        self.assertEqual({c for ws in after if ws.title != "Revision log" for c in fills(ws)}, {BLUE}, "the look asked for earlier was lost")
        lines = chat.log()
        figure = next(x for x in lines if x["What changed"].startswith("Figure corrected"))
        self.assertEqual((figure["Old value"], figure["New value"], figure["What you said"]), (425000, 452000, f"Inventories current year should be 4,52,000 … {GROUNDS}"))
        self.assertIn("balance_sheet.xlsx", figure["Where"])
        change = next(x for x in lines if x["What changed"].startswith("Worked out again: Inventories, Change") and "%" not in x["What changed"])
        self.assertEqual((change["Old value"], change["New value"]), (25000, 52000))
        self.assertEqual([x["No."] for x in lines], list(range(1, len(lines) + 1)))
        self.assertIn("client's file shows 4,25,000", str([c.comment.text for ws in after for r in ws.iter_rows() for c in r if c.comment]))

    def test_the_client_file_is_never_changed(self):
        chat = Conversation(self)
        chat.correct("Bharat's PF should be 1,620")
        stored = {hashlib.sha256(p.read_bytes()).hexdigest() for p in self.tmp.rglob("*.xlsx")}
        for name, data in FILES.items():
            self.assertIn(hashlib.sha256(data).hexdigest(), stored, name)
        lines = [x for x in chat.log() if x["What changed"].startswith("Figure corrected")]
        self.assertIn("payroll.xlsx", lines[0]["Where"])
        self.assertIn("still shows 1,260", chat.final["content"])

    def test_one_short_question_when_it_is_not_clear(self):
        chat = Conversation(self)
        held = chat.data()
        for wording in ("this is wrong", "make it blue", "the formatting is not good", "it should be 4,52,000 I think"):
            with self.subTest(wording):
                final = chat.say(wording)
                question = final["clarification"]["question"]
                self.assertEqual(final["status"], "NEEDS_INPUT")
                self.assertTrue(final["content"].endswith(question))
                self.assertEqual(question.count("?"), 1, question)
                self.assertLess(len(question), 200)
                self.assertEqual(chat.data(), held, "the workbook was changed before the question was answered")
                chat.say("leave it")
                self.assertEqual(chat.final["status"], "COMPLETED")
        chat.say("make it blue")
        final = chat.say("the titles")
        self.assertEqual(final["status"], "COMPLETED")
        self.assertIn("make it blue … the titles", [x["What you said"] for x in chat.log()])
        row = row_of(chat.book()["Payroll"], "Bharat")
        final = chat.say(f"row {row} in payroll is wrong")
        options = final["clarification"]["options"]
        self.assertIn("PF shown 1,260", options)
        final = chat.say("PF shown")
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertIn("instead of 1,260", final["content"])
        final = chat.correct("1,620")
        self.assertEqual(final["status"], "COMPLETED")
        self.assertIn(1620, [c.value for c in chat.book()["Payroll"][row_of(chat.book()["Payroll"], "Bharat")]])

    def test_an_open_question_does_not_hold_up_another_request(self):
        chat = Conversation(self)
        self.assertEqual(chat.say("Bharat's PF is wrong")["status"], "NEEDS_INPUT")
        asked = corrections.Unclear("Bharat's PF is wrong", "What should it be?", [], "new", corrections.Figure("Bharat's PF is wrong", clues=["bharat", "pf"]))
        known = Known(["Payroll", "Index"], {"bharat", "kulkarni", "pf", "payroll", "shown"}, [])
        for text in ("make a payroll summary for 2025-26", "set up a meeting on 12 march", "who has the highest net pay", "send me the bank details", "list all invoices above 1 lakh"):
            with self.subTest(text):
                self.assertIsNone(corrections.complete(asked, text, known))
        for text in ("1,620", "it should be 1,620", "use 1,620", "1620 hoga"):
            with self.subTest(text):
                self.assertEqual([w.new for w in corrections.complete(asked, text, known)], [1620])
        self.assertIn("**1,620**", chat.correct("1,620")["content"])

    def test_a_check_that_was_left_out_is_made(self):
        chat = Conversation(self, "check PF and ESI", ["payroll.xlsx"])
        self.assertNotIn("Control totals", chat.first.sheetnames)
        final = chat.say("you missed the control totals")
        self.assertEqual(final["status"], "COMPLETED", final["content"])
        total = sum(basic for _, basic, *_ in STAFF)
        self.assertIn(total, [c.value for r in chat.book()["Control totals"].iter_rows() for c in r])
        self.assertTrue(any(x["What changed"] == "Check added: Control totals" for x in chat.log()))
        final = chat.say("you forgot the depreciation check")      # there is no fixed asset register
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("fixed asset register", final["content"])
        self.assertNotIn("Depreciation", chat.book().sheetnames)

    def test_a_check_the_program_does_not_have_stays_open(self):
        chat = Conversation(self)
        final = chat.say("you missed the gratuity check")
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("no check for gratuity", final["content"].casefold())
        index = str(values(chat.book()["Index"]))
        self.assertIn("Not finished", index)
        self.assertIn("Gratuity check", index)
        chat.say("make the header blue")                              # a later change does not hide what is open
        self.assertIn("Not finished", str(values(chat.book()["Index"])))

    def test_undo_brings_the_version_before_back(self):
        chat = Conversation(self)
        chat.correct("Bharat's PF should be 1,620")
        chat.say("undo")
        self.assertEqual(chat.final["status"], "COMPLETED")
        for ws in chat.first:
            if ws.title != "Index":
                self.assertEqual(values(chat.book()[ws.title]), values(ws), ws.title)
        self.assertTrue(chat.log()[-1]["What changed"].startswith("Undone"))
        self.assertTrue(any(x["What changed"].startswith("Figure corrected") for x in chat.log()), "the log must keep the change that was undone")
        chat.correct("Chitra's net pay should be 14,000")             # and work goes on from the version that came back: 16,000 − 1,440 − 120 is 14,440
        self.assertIn(1260, [c.value for c in chat.book()["Payroll"][row_of(chat.book()["Payroll"], "Bharat")]])
        self.assertIn("Chitra Reddy", chat.final["content"])

    def test_several_corrections_in_one_message(self):
        chat = Conversation(self)
        final = chat.say(f"Make the header green, Bharat's PF should be 1,620 because of a {GROUNDS}, and you missed the TDS check")
        self.assertEqual(final["status"], "PARTIAL")                   # the third cannot be done, and the first two are
        said = [x["What changed"] for x in chat.log()]
        for start in ("Header rows: fill colour", "Figure corrected: Bharat Kulkarni", "Asked for, not done: TDS"):
            self.assertTrue(any(s.startswith(start) for s in said), (start, said))

    def test_a_chat_changes_only_its_own_workbook(self):
        mine, other = Conversation(self), Conversation(self)
        held = mine.data()
        other.say("make the header blue")
        self.assertEqual(mine.data(), held)
        self.assertNotEqual(other.data(), held)

    def test_a_workbook_the_checks_did_not_make(self):
        """The bank reconciliation has a writer of its own: its look can be changed and a check added; the log is the same."""
        books = [["Date", "Particulars", "Voucher", "Debit", "Credit"], ["01/03/2026", "Opening balance", None, 50000, None], ["03/03/2026", "Rent paid", "P1", None, 12000], ["05/03/2026", "Sale to Rao", "R1", 30000, None], ["28/03/2026", "Cheque to Das", "P2", None, 7000]]
        bank = [["Date", "Description", "Withdrawal", "Deposit", "Balance"], ["01/03/2026", "Opening balance", None, None, 50000], ["04/03/2026", "Rent paid", 12000, None, 38000], ["06/03/2026", "Sale to Rao", None, 30000, 68000], ["31/03/2026", "Bank charges", 500, None, 67500]]
        with mock.patch.dict(FILES, {"bank_book.xlsx": book(Bank=books), "bank_statement.xlsx": book(Statement=bank)}):
            chat = Conversation(self, "do the bank reconciliation", ["bank_book.xlsx", "bank_statement.xlsx"])
        chat.say("header blue karo")
        self.assertEqual(chat.final["status"], "COMPLETED", chat.final["content"])
        self.assertEqual(chat.log()[0]["What changed"], "Header rows: fill colour")


class WhatThePageAdds(base.PhaseAServer):
    """The page adds the user's preferences and the engagement's name to every message. They are for the model and no part of the request."""

    def test_a_single_check_is_not_held_open_by_them(self):
        chat = Conversation(self, "check PF and ESI", ("payroll.xlsx",))
        self.assertNotIn("Engagement context", chat.final["content"])

    def test_they_reach_the_model_and_nothing_else(self):
        service, user = self.state.engagement_assistant, self.state.platform.db.get_user_by_email("auditor@genesisai.local")["id"]
        prepared = service.prepare_turn(user, self.engagement, "What is materiality?" + PAGE)
        try:
            self.assertEqual((prepared.session["title"], prepared.plan.prompt), ("What is materiality?", "What is materiality?"))
            self.assertIn("figures stated explicitly", prepared.preferences)
        finally:
            prepared.close()


class WhatIsMeant(unittest.TestCase):
    KNOWN = Known(["Index", "Analytical review", "Trial balance", "Ledger review", "Bank reconciliation", "Payroll", "Depreciation", "Control totals", "Not done and why"], set(), ["trial_balance.xlsx"])

    def kinds(self, text):
        return [type(w).__name__ for w in corrections.read(text, self.KNOWN) if not getattr(w, "soft", False)]

    def test_ordinary_requests_are_left_alone(self):
        for text in ("check the trial balance", "reconcile the bank", "who is the largest debtor", "why is row 12 flagged?", "what is section 40A(3)?", "is the header blue?", "thanks", "theek hai", "summarise this document",
                     "prepare a workpaper for trade receivables", "make prepaid workpaper and also check the amortisation", "find missing invoice numbers", "which figures are wrong in this file?", "find what is wrong in these files",
                     "check which amounts are wrong and list them", "Check PF, ESI and net pay in this salary register against the rules sheet and list the employees where it is wrong, with the correct amount.",
                     "sale dated 02/04/2026 is after the cut-off", "The Borrower may prepay the loan in whole or in part with 30 days' written notice.", "Trips above 300 km must have a second driver.", "sabse bada party kaun hai",
                     "poora kaam kar do is client ka", "sab check karo aur ek letter client ke liye bana do", "forget lesson 1", "do not do a reconciliation", "gross block of the building", "give me the list in word"):
            with self.subTest(text):
                self.assertEqual(self.kinds(text), [])

    def test_which_figure_is_the_new_one(self):
        for text, old, new in (("change 4,25,000 to 4,52,000", 425000, 452000), ("it should be 4,52,000 not 4,25,000", 425000, 452000), ("4,52,000 instead of 4,25,000", 425000, 452000), ("4,25,000 is wrong, correct figure is 4,52,000", 425000, 452000),
                               ("the total is 4,52,000, you have put 4,25,000", 425000, 452000), ("total 4,52,000 hai, 4,25,000 nahi", 425000, 452000), ("row 12 should be nil", None, 0), ("the schedule prepared by client is wrong in row 12, should be 45,000", None, 45000),
                               ("4,25,000 nahi 4,52,000 hona chahiye", 425000, 452000), ("4,25,000 ki jagah 4,52,000 karo", 425000, 452000), ("row 12 should be 4.52 lakh", None, 452000), ("row 12 should be (4,52,000)", None, -452000), ("the rate in row 9 should be 15%", None, 15)):
            with self.subTest(text):
                found, = corrections.read(text, self.KNOWN)
                self.assertEqual((found.old, found.new), (old, new))

    def test_places(self):
        found, = corrections.read("row 12 of trial_balance.xlsx should be 5,000", self.KNOWN)
        self.assertEqual((found.file, found.row, found.new), ("trial_balance.xlsx", 12, 5000))
        found, = corrections.read("cell D14 in payroll should be 5,000", self.KNOWN)
        self.assertEqual((found.cell, found.sheets), ("D14", ["Payroll"]))
        found, = corrections.read("make the header green and the font Arial", self.KNOWN)[:1]
        self.assertEqual((found.part, found.do, found.value[1]), ("header", "fill", "green"))
        found, = corrections.read("make the header text yellow", self.KNOWN)
        self.assertEqual((found.part, found.do), ("header", "colour"))


    def test_every_name_in_a_message_is_taken(self):
        found = corrections.read("Prepared by Asha Rao and reviewed by CA Suresh Iyer, client name should be Shree & Sons Ltd", self.KNOWN)
        self.assertEqual([(w.what, w.new) for w in found], [("prepared", "Asha Rao"), ("reviewed", "CA Suresh Iyer"), ("client", "Shree & Sons Ltd")])
        found = corrections.read("preparer is Asha, reviewer is CA Mehta", self.KNOWN)
        self.assertEqual([(w.what, w.new) for w in found], [("prepared", "Asha"), ("reviewed", "CA Mehta")])

    def test_a_remark_that_fits_no_pattern_is_asked_about_and_other_talk_is_not(self):
        known = Known(self.KNOWN.sheets, {"bharat", "kulkarni", "pf", "net", "pay", "shown"}, [])
        for text in ("not happy with this", "this does not look professional", "something is off", "there is an error in your work", "the data in these files is wrong"):
            with self.subTest(text):
                self.assertTrue(corrections.may_be_a_remark(text))
                self.assertTrue(all(isinstance(w, corrections.Unclear) for w in corrections.remarks(text, known)) and corrections.remarks(text, known))
        found, = corrections.remarks("Bharat Kulkarni net pay 17,382", known)   # a name and a number: asked about before anything is changed
        self.assertEqual((found.new, found.unsure), (17382, True))
        for text in ("thanks, looks good", "ok great", "what does section 40A(3) say", "send me a summary of the loan covenants", "kitne employees hai payroll me", "list all invoices above 1 lakh", "compare this year sales with last year"):
            with self.subTest(text):
                self.assertEqual(corrections.remarks(text, known), [])


class TheStoredFile(base.PhaseAServer):
    """ArtifactService.revise: the file is replaced as a whole or not at all."""

    def test_a_failed_change_leaves_the_file_as_it_was(self):
        chat = Conversation(self)
        artifacts, held = self.state.platform.artifacts, chat.data()
        for bad in (lambda target: target.write_bytes(b"not a workbook"), lambda target: (_ for _ in ()).throw(ValueError("stopped"))):
            with self.assertRaises((ArtifactError, ValueError)):
                artifacts.revise(self.engagement, chat.id, bad)
            self.assertEqual(chat.data(), held)
        self.assertIsNone(artifacts.previous(self.engagement, chat.id))
        changed = artifacts.revise(self.engagement, chat.id, lambda target: target.write_bytes(book(One=[["changed"]])))
        self.assertEqual(changed["sha256"], hashlib.sha256(chat.data()).hexdigest())
        self.assertEqual(artifacts.previous(self.engagement, chat.id).read_bytes(), held)
        self.assertEqual(changed["id"], chat.id)


if __name__ == "__main__":
    unittest.main()
