"""The revisions of a workpaper as SA 230 wants them: who changed it, when, in which words, why and on what evidence; every version kept and
open to be read; no figure of the client changed without a reason and evidence; and no sign-off that outlives a change or comes from the
person who did the work. Parties, figures and documents are made up."""

import sqlite3
import sys
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

sys.path[:0] = [str(Path(__file__).parent)]
import test_phase_a as base  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_corrections import Conversation, InTheChat as _Chat, row_of, values  # noqa: E402

from audit_agent.platform.artifacts import ArtifactError, ArtifactService  # noqa: E402
from audit_agent.workpapers import corrections, grounds, pack, revision  # noqa: E402
from audit_agent.workpapers.corrections import Figure, Known  # noqa: E402

del _Chat   # its tests run in their own file

OLD, NEW = 1260, 1620
CONFIRMATION = book(PF=[["Provident fund challan, March 2026"], ["Employee", "PF"], ["Anita Menon", 1800], ["Bharat Kulkarni", NEW]])


def pf(chat):
    """The client's figure as the workbook shows it, in the column after the name; the one beside it is worked out by the program."""
    return values(chat.book()["Payroll"])[row_of(chat.book()["Payroll"], "Bharat") - 1][1]


class ClientFigures(base.PhaseAServer):
    """Point 6: a figure of the client gives way only to a reason and an evidence reference."""

    def holds(self, chat, said):
        self.assertEqual(said["status"], "PARTIAL", said["content"])
        self.assertEqual(pf(chat), OLD)
        self.assertEqual(said["content"].count("?"), 1, said["content"])
        self.assertTrue(said["clarification"]["question"])

    def last(self, chat):
        return next(x for x in reversed(chat.log()) if x["What changed"].startswith("Figure corrected"))

    def test_both_in_the_message_change_the_figure_at_once(self):
        for words, why, proof in (("Bharat's PF should be 1,620 because 12% of the basic is 1,620, see PF challan CH-88", "12% of the basic", "CH-88"),
                                  ("Bharat ka PF 1,620 hona chahiye kyunki typing mistake hai, challan CH-88 dekho", "typing mistake", "CH-88"),
                                  ("pf of bharat shud be 1,620 - typo in the register, as per payroll.xlsx and challan CH-88", "typo", "payroll.xlsx")):
            with self.subTest(words=words):
                chat = Conversation(self, files=("payroll.xlsx",))
                said = chat.say(words)
                self.assertEqual(said["status"], "COMPLETED", said["content"])
                self.assertEqual(pf(chat), NEW)
                line = self.last(chat)
                self.assertIn(why, line["Why"])
                self.assertIn(proof, line["Evidence"])
                self.assertEqual((line["What you said"], line["Old value"], line["New value"]), (words, OLD, NEW))

    def test_without_them_the_old_figure_stays_and_each_is_asked_for(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        self.holds(chat, chat.say("Bharat's PF should be 1,620"))
        said = chat.say("typing mistake")                                  # the reason alone is not enough
        self.holds(chat, said)
        self.assertIn("typing mistake", said["content"])
        self.assertIn("document", said["clarification"]["question"])
        said = chat.say("challan CH-88")
        self.assertEqual(said["status"], "COMPLETED", said["content"])
        self.assertEqual(pf(chat), NEW)
        self.assertEqual((self.last(chat)["Why"], self.last(chat)["Evidence"].split(" – ")[0]), ("typing mistake", "challan CH-88"))

    def test_evidence_without_a_reason_asks_for_the_reason(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        said = chat.say("Bharat's PF should be 1,620, challan CH-88")
        self.holds(chat, said)
        self.assertNotIn("Which document", said["content"])
        self.assertEqual(chat.say("galti se galat type hua tha")["status"], "COMPLETED")
        self.assertEqual(pf(chat), NEW)

    def test_yes_is_no_reason_and_the_figure_can_be_left(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("Bharat's PF should be 1,620")
        for words in ("yes", "ok"):
            self.holds(chat, chat.say(words))
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("Bharat's PF should be 1,620")
        chat.say("leave it")
        self.assertEqual(pf(chat), OLD)
        self.assertEqual(chat.say("make the header blue")["status"], "COMPLETED")      # nothing is held against the next request

    def test_a_file_sent_with_the_correction_is_the_evidence(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        sent = self.upload("pf_challan_march.xlsx", CONFIRMATION)
        said = chat.say("Bharat's PF should be 1,620, it was a typing mistake, see pf_challan_march.xlsx", [*chat.ids, sent])
        self.assertEqual(pf(chat), NEW, said["content"])
        self.assertIn("pf_challan_march.xlsx", self.last(chat)["Evidence"])

    def test_a_file_can_be_the_answer(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        self.holds(chat, chat.say("Bharat's PF should be 1,620 because the digits were swapped"))
        said = chat.say("here is the challan", [*chat.ids, self.upload("challan_ch_88.xlsx", CONFIRMATION)])
        self.assertEqual((said["status"], pf(chat)), ("COMPLETED", NEW), said["content"])
        self.assertEqual((self.last(chat)["Why"], self.last(chat)["Evidence"].split(" – ")[0]), ("the digits were swapped", "challan_ch_88.xlsx"))

    def test_handing_a_file_over_is_no_reason(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        self.holds(chat, chat.say("Bharat's PF should be 1,620"))
        said = chat.say("ye raha challan", [*chat.ids, self.upload("ch_88.xlsx", CONFIRMATION)])
        self.holds(chat, said)
        self.assertEqual(said["clarification"]["question"], "What is the reason for the change?")
        said = chat.say("digits swapped")
        self.assertEqual(said["status"], "COMPLETED", said["content"])
        self.assertEqual((self.last(chat)["Why"], self.last(chat)["Evidence"].split(" – ")[0]), ("digits swapped", "ch_88.xlsx"))

    def test_a_file_from_an_earlier_message_is_evidence_only_by_name(self):
        chat = Conversation(self, files=("payroll.xlsx", "balance_sheet.xlsx"))
        chat.say("make the header blue", [*chat.ids, self.upload("pf_challan_march.xlsx", CONFIRMATION)])
        said = chat.say("Bharat's PF should be 1,620 because of a typing mistake")
        self.holds(chat, said)
        self.assertIn("Which document", said["clarification"]["question"])
        self.assertEqual(chat.say("pf_challan_march.xlsx")["status"], "COMPLETED")
        self.assertIn("a file of this engagement", self.last(chat)["Evidence"])

    def test_the_file_the_wrong_figure_came_from_proves_nothing(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        said = chat.say("Bharat's PF should be 1,623 because of a typing mistake, payroll.xlsx")
        self.assertEqual(said["status"], "PARTIAL", said["content"])
        self.assertIn("does not stand in it", said["content"])
        self.assertEqual(pf(chat), OLD)

    def test_several_figures_wait_for_one_answer_and_other_changes_do_not_wait(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        said = chat.say("make the header blue, Bharat's PF should be 1,620 and Chitra's net pay should be 14,000")
        self.assertEqual(said["status"], "PARTIAL", said["content"])
        self.assertIn("Header rows: fill colour", [x["What changed"] for x in chat.log()])
        self.assertEqual(pf(chat), OLD)
        said = chat.say("both were typed wrong, wage register WR-3")
        self.assertEqual(pf(chat), NEW, said["content"])
        lines = [x for x in chat.log() if x["What changed"].startswith("Figure corrected")]
        self.assertEqual(len(lines), 2, said["content"])
        self.assertEqual({x["Why"] for x in lines}, {"both were typed wrong"})
        self.assertTrue(all(x["Evidence"].startswith("wage register WR-3") for x in lines))


class TheTrail(base.PhaseAServer):
    """Point 4: By, When and Why on the workpaper, for every change made through the chat."""

    def test_every_change_names_who_when_and_why(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("make the header blue because the partner asked for it")
        chat.say("Bharat's PF should be 1,620 because of a typo, challan CH-88")
        chat.say("undo that because the challan was for April")
        lines = chat.log()
        name = self.server_user()["full_name"]
        for line in lines:
            self.assertTrue(line["By"].startswith(name), line)
            self.assertTrue(str(line["When"]).startswith(datetime.now().strftime("%d/%m/%Y")), line)
            self.assertTrue(line["What you said"] and line["Why"], line)
        self.assertIn("the partner asked for it", lines[0]["Why"])
        self.assertEqual((lines[-1]["What changed"][:6], lines[-1]["Why"]), ("Undone", "the challan was for April"))
        self.assertEqual(pack.LOG_COLUMNS[1:5], ["By", "When", "What you said", "Why"])

    def test_no_reason_is_said_so(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("make the header blue")
        self.assertEqual({x["Why"] for x in chat.log()}, {grounds.NO_REASON})

    def server_user(self):
        return self.call("GET", "/api/auth/me")[1]["user"]

    def test_a_log_from_before_is_read_and_goes_on_in_the_new_columns(self):
        wb = Workbook()
        ws = wb.active
        ws.title = pack.LOG
        for row in (["Revision log"], [], ["No.", "Date", "What you said", "What changed", "Where", "Old value", "New value"],
                    [1, "04/11/2026 10:20", "rent should be 900", "Figure corrected: Rent", "Costs, row 5", 800, 900]):
            ws.append(row)
        held = pack.read_log(wb)
        self.assertEqual(dict(zip(pack.LOG_COLUMNS, held[0])), {"No.": 1, "By": None, "When": "04/11/2026 10:20", "What you said": "rent should be 900", "Why": None, "Evidence": None,
                                                                "What changed": "Figure corrected: Rent", "Where": "Costs, row 5", "Old value": 800, "New value": 900})
        pack.write_log(wb, [[None, "R. Iyer", "02/01/2027 09:00", "make it blue", "house style", None, "Header rows", "Costs", None, None]])
        again = pack.read_log(wb)
        self.assertEqual([x[1:5] for x in again], [[None, "04/11/2026 10:20", "rent should be 900", None], ["R. Iyer", "02/01/2027 09:00", "make it blue", "house style"]])


class EveryVersion(base.PhaseAServer):
    """Point 5: no version is lost, and each can be opened."""

    def versions(self, chat, token="auditor"):
        status, got = self.call("GET", f"/api/engagements/{self.engagement}/artifacts/{chat.id}/versions", token=token)
        self.assertEqual(status, 200, got)
        return got

    def test_each_version_can_be_opened_and_says_who_when_and_why(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        held = [chat.data()]
        for words in ("make the header blue", "Bharat's PF should be 1,620 because of a typo, challan CH-88", "undo"):
            chat.say(words)
            held.append(chat.data())
        got = self.versions(chat)["versions"]
        self.assertEqual([v["version"] for v in got], [4, 3, 2, 1])
        self.assertEqual([v["current"] for v in got], [True, False, False, False])
        for v in got:
            status, headers, data = self.raw("GET", v["download_url"])
            self.assertEqual((status, data), (200, held[v["version"] - 1]), v)
            self.assertTrue(v["by"] and v["at"], v)
        self.assertIn("version 3", self.raw("GET", got[1]["download_url"])[1]["Content-Disposition"])
        figure = got[1]
        self.assertEqual((figure["request"], figure["reason"]), ("Bharat's PF should be 1,620 because of a typo, challan CH-88", "a typo"))
        self.assertIn("CH-88", figure["evidence"])

    def test_nobody_outside_opens_a_version(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("make the header blue")
        path = f"/api/engagements/{self.engagement}/artifacts/{chat.id}/versions"
        self.assertEqual(self.raw("GET", f"{path}/1/download", token="client")[0], 403)
        self.assertEqual(self.raw("GET", path, token=None)[0], 401)
        self.assertEqual(self.raw("GET", f"{path}/9/download")[0], 404)
        self.assertEqual(self.raw("GET", f"/api/engagements/{self.other}/artifacts/{chat.id}/versions/1/download", token="admin")[0], 404)


class TheRegister(unittest.TestCase):
    """The file register by itself: a copy made before every version was kept, a version that was tampered with."""

    def setUp(self):
        import tempfile
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.register = ArtifactService(self.dir.name)
        self.made = self.register.create(engagement_id="e1", org_id=None, session_id="s1", user_id="u1", kind="working_paper", filename="rent.txt", file_type="txt", generator=lambda p: p.write_text("rent 800"))

    def change(self, text, by="u1"):
        return self.register.revise("e1", self.made["id"], lambda p: p.write_text(text), by=by, request=text)

    def test_ten_changes_keep_eleven_versions(self):
        for n in range(10):
            self.change(f"rent {900 + n}")
        held = self.register.versions("e1", self.made["id"])
        self.assertEqual([v["version"] for v in held], list(range(11, 0, -1)))
        self.assertEqual([self.register.locate_version("e1", self.made["id"], n)[0].read_text() for n in (1, 2, 11)], ["rent 800", "rent 900", "rent 909"])
        self.assertEqual(self.register.previous("e1", self.made["id"]).read_text(), "rent 908")

    def test_the_single_copy_of_before_is_taken_over(self):
        path, _ = self.register.locate("e1", self.made["id"])
        (path.parent / "previous").mkdir()
        (path.parent / "previous" / path.name).write_text("rent 700")
        self.assertEqual(self.register.previous("e1", self.made["id"]).read_text(), "rent 700")
        self.change("rent 950")
        self.assertEqual([self.register.locate_version("e1", self.made["id"], n)[0].read_text() for n in (1, 2, 3)], ["rent 700", "rent 800", "rent 950"])

    def test_a_changed_copy_is_not_handed_out(self):
        self.change("rent 950")
        kept, _ = self.register.locate_version("e1", self.made["id"], 1)
        kept.write_text("rent 1")
        with self.assertRaises(ArtifactError):
            self.register.locate_version("e1", self.made["id"], 1)

    def test_a_failed_change_leaves_no_version(self):
        with self.assertRaises(ArtifactError):
            self.register.revise("e1", self.made["id"], lambda p: p.write_text(""), by="u1")
        self.assertEqual([v["version"] for v in self.register.versions("e1", self.made["id"])], [1])
        self.assertEqual(self.register.locate("e1", self.made["id"])[0].read_text(), "rent 800")

    def test_nobody_signs_what_they_made_or_changed(self):
        self.change("rent 950", by="u2")
        for user in ("u1", "u2"):
            with self.assertRaises(PermissionError):
                self.register.review("e1", self.made["id"], user, "approve")
        self.assertEqual(self.register.review("e1", self.made["id"], "u3", "approve")["review_status"], "APPROVED")

    def test_a_version_that_moved_on_is_not_signed(self):
        seen = self.register.get(self.made["id"])["sha256"]
        self.change("rent 950", by="u1")
        with self.assertRaises(ArtifactError):
            self.register.review("e1", self.made["id"], "u3", "approve", seen)

    def test_a_register_of_before_gets_the_new_columns(self):
        with closing(sqlite3.connect(self.register.db_path)) as db, db:
            for column in ("version", "review_status", "reviewed_by", "reviewed_at"):
                db.execute(f"ALTER TABLE artifacts DROP COLUMN {column}")
            db.execute("DROP TABLE artifact_versions")
        again = ArtifactService(self.dir.name)
        self.assertEqual((again.get(self.made["id"])["version"], again.get(self.made["id"])["review_status"]), (1, "DRAFT"))


class SignOff(base.PhaseAServer):
    """Point 7: a change takes the sign-off away, and the reviewer is somebody else than the preparer."""

    def review(self, chat, token, action="approve", **more):
        return self.call("POST", f"/api/engagements/{self.engagement}/artifacts/{chat.id}/review", {"action": action, **more}, token=token)

    def newest(self, chat):
        return self.call("GET", f"/api/engagements/{self.engagement}/artifacts/{chat.id}/versions")[1]["versions"][0]

    def test_a_change_takes_the_sign_off_away(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        status, refused = self.review(chat, "auditor")
        self.assertEqual(status, 403, refused)
        self.assertEqual(self.review(chat, "client")[0], 403)
        status, signed = self.review(chat, "admin")
        self.assertEqual((status, signed["artifact"]["review_status"]), (200, "APPROVED"), signed)
        chat.say("make the header blue")
        now = self.newest(chat)
        self.assertEqual((now["version"], now["review_status"], now["reviewed_by"]), (2, "PENDING_REVIEW", ""))
        self.assertEqual(self.review(chat, "auditor")[0], 403)
        self.assertEqual(self.review(chat, "admin")[0], 200)
        before = self.call("GET", f"/api/engagements/{self.engagement}/artifacts/{chat.id}/versions")[1]["versions"][1]
        self.assertEqual(before["review_status"], "APPROVED")               # version 1 stays what it was: signed

    def test_a_question_about_a_figure_takes_nothing_away(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        self.assertEqual(self.review(chat, "admin")[0], 200)
        chat.say("Bharat's PF should be 1,620")
        self.assertEqual(self.newest(chat)["review_status"], "APPROVED")

    def test_sent_back_says_what_has_to_be_changed(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        self.assertEqual(self.review(chat, "admin", "reject", note="tie the PF to the challan")[0], 200)
        self.assertEqual((self.newest(chat)["review_status"], self.newest(chat)["review_note"]), ("REJECTED", "tie the PF to the challan"))
        self.assertEqual(self.review(chat, "admin", "archive")[0], 409)

    @staticmethod
    def signed(chat):
        return [str(c.value) for ws in chat.book() if ws.title != "Revision log" for row in ws.iter_rows() for c in row if isinstance(c.value, str) and "Farah Qureshi" in c.value]

    def test_the_name_in_the_workbook_goes_with_the_next_change(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        said = chat.say("reviewed by Farah Qureshi")
        self.assertTrue(self.signed(chat), said["content"])
        self.assertIn("name only", said["content"])
        said = chat.say("make the header blue")
        self.assertFalse(self.signed(chat))
        self.assertIn("reviewed again", said["content"])
        self.assertTrue(any(x["What changed"].startswith("Sign-off taken back") for x in chat.log()))
        chat.say("undo")
        self.assertFalse(self.signed(chat), "the version that came back was never signed by anybody")

    def test_the_preparer_is_not_written_down_as_reviewer(self):
        chat = Conversation(self, files=("payroll.xlsx",))
        chat.say("prepared by Farah Qureshi")
        said = chat.say("reviewed by farah qureshi")
        self.assertEqual(said["status"], "PARTIAL", said["content"])
        self.assertIn("somebody else", said["content"])

    def test_a_workpaper_of_the_register(self):
        status, made = self.call("POST", "/api/workpapers", {"engagement_id": self.engagement, "wp_ref": "WP-R7", "audit_area": "Rent", "objective": "Rent is complete", "procedure_performed": "Read the leases",
                                                             "conclusion": "Rent is complete."})
        self.assertEqual(status, 201, made)
        path = f"/api/workpapers/{made['workpaper']['id']}"
        self.assertEqual(self.call("POST", path, {"action": "submit"})[0], 200)
        self.assertEqual(self.call("POST", path, {"action": "approve"})[0], 403)                        # the preparer
        self.assertEqual(self.call("POST", path, {"action": "approve", "conclusion": "Rent is short by 9,000."}, token="admin")[0], 409)   # an approval changes nothing
        status, done = self.call("POST", path, {"action": "approve"}, token="admin")
        self.assertEqual((status, done["workpaper"]["approval_status"]), (200, "APPROVED"), done)
        status, now = self.call("POST", path, {"conclusion": "Rent is short by 9,000.", "reason": "a lease was found"})
        paper = now["workpaper"]
        self.assertEqual((status, paper["approval_status"], paper["reviewed_by"]), (200, "PENDING_REVIEW", None), now)
        last = paper["history"][-1]
        self.assertEqual((last["changed"]["conclusion"]["old"], last["reason"]), ("Rent is complete.", "a lease was found"))
        self.assertTrue(last["by"] and last["at"])


class ReadingTheGrounds(unittest.TestCase):
    """What a message gives as its reason and as its evidence, read by where it stands and not by a list of reasons."""
    KNOWN = Known(["Index", "Stock"], {"cement", "value", "stock", "bags"}, ["stock_sheet.xlsx", "count_memo.pdf", "gate_register.xlsx"], [], {48000.0}, set(), ["gate_register.xlsx"])

    def test_reason_and_evidence(self):
        for words, why, proof in (
                ("cement value should be 52,000 because two lorries came late, GRN-118", "two lorries came late", "GRN-118"),
                ("cement value 52,000 hona chahiye kyunki do lorry late aayi, GRN-118 dekho", "do lorry late aayi", "GRN-118 dekho"),
                ("cement value should be 52,000, one delivery was left out, count_memo.pdf", "one delivery was left out", "count_memo.pdf"),
                ("as per count_memo.pdf cement value should be 52,000, digits were swapped", "digits were swapped", "count_memo.pdf"),
                ("as per GRN-118 cement value should be 52,000 because digits were swapped", "digits were swapped", "GRN-118"),
                ("as per supplier letter dated 4 April 2026 cement value should be 52,000", "", "supplier letter dated 4 April 2026"),
                ("gate_register.xlsx ke hisaab se cement value 52,000 hona chahiye", "", "gate_register.xlsx"),
                ("as per row 9 cement value should be 52,000", "", ""),
                ("cement value should be 52,000", "", ""),
                ("cement value should be 52,000 and make the header blue", "", ""),
                ("cement value should be 52,000, please do it fast", "", "")):
            with self.subTest(words=words):
                request, got = grounds.of(words, self.KNOWN)
                self.assertEqual([w.new for w in corrections.read(request, self.KNOWN) if isinstance(w, Figure)], [52000], request)
                if words.endswith("fast"):
                    self.assertEqual(got.proof, "")                          # hurry is no evidence, so the figure is asked about
                    continue
                self.assertEqual((got.why, got.proof), (why, proof))

    def test_another_request_is_no_answer(self):
        held = Figure("cement value should be 52,000", new=52000)
        for words in ("make the header blue", "you missed the GST check", "what is the total?"):
            self.assertIsNone(grounds.answered(held, words, self.KNOWN), words)
        self.assertEqual(grounds.answered(held, "ok", self.KNOWN), [held])             # no reason: it is asked again
        self.assertEqual(grounds.answered(held, "leave it", self.KNOWN), [])

    def test_the_sign_off_of_a_workbook(self):
        wb = Workbook()
        ws = wb.active
        for row in (["Prepared by", "Reviewed by"], ["Name: Uma Rao", "Name: Vikram Shah"], ["Date: 1 Jan 2027", "Date: 2 Jan 2027"]):
            ws.append(row)
        self.assertEqual(revision.unsigned(wb, {"names": {"reviewed": "Vikram Shah"}, "renamed": {}}), ["Reviewed by Vikram Shah"])
        self.assertEqual([[c.value for c in r] for r in ws.iter_rows(min_row=2, max_row=3, max_col=2)], [["Name: Uma Rao", "Name:"], ["Date: 1 Jan 2027", "Date:"]])


if __name__ == "__main__":
    unittest.main()
