"""Additional bank-versus-books matching stages (audit_agent/tools/bank_stages.py) and the workbook sections built from them.

Synthetic data only. ``tests/fixtures/bank_stage_reference.json`` holds scenario outcomes and planted-truth recovery counts
produced by running the BOTS bank engine (see its provenance line); these tests need neither the BOTS file nor Node.
"""

import io
import json
import sys
import unittest
from collections import defaultdict
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402

from audit_agent.tools import bank_stages  # noqa: E402
from audit_agent.tools.analyzer import multi_pass_reconcile  # noqa: E402

REFERENCE = json.loads((Path(__file__).parent / "fixtures" / "bank_stage_reference.json").read_text())
# Scenarios where GenesisAI's own engine (not these stages) decides differently from BOTS, with the reason.
KNOWN_DIFFERENCES = {
    "L_day_total_no_refs": "GenesisAI's same-day exact-total group matches three unrelated receipts and payments; BOTS leaves them open (review item here)",
    "T_neg_pos_books_offset": "same reference, different amount: GenesisAI pairs them as an amount mismatch; BOTS leaves the offsetting book entries open",
    "U2_nearby_dates_strangers": "GenesisAI's existing multi-day total group matches two entries of different parties; BOTS refuses it",
}


def rows(case):
    books = [{"date": r["date"], "reference": r.get("ref2") or "", "cheque_no": r.get("chq") or "", "voucher": r["vch"],
              "narration": r["vch"] if "(" in r["vch"] else f'{r["party"]} {r["vch"]}'.strip(), "amount": r["amt"], "source_row": i + 2} for i, r in enumerate(case["books"])]
    bank = [{"date": r["date"], "reference": r.get("ref") or "", "narration": r["narr"], "amount": r["amt"], "source_row": i + 2} for i, r in enumerate(case["bank"])]
    return books, bank


def reconcile(case, stages=True):
    books, bank = rows(case)
    result = multi_pass_reconcile(books, bank, max_combination_size=28, allow_unconfirmed_date_amount=True, expose_views=stages)
    return bank_stages.apply(result) if stages else result


def open_lines(result):
    return {"books": sorted(r["source_row"] for r in result["unmatched_left"]), "bank": sorted(r["source_row"] for r in result["unmatched_right"])}


def links(result):
    found = []
    for key in ("pass1_reference_matches", "pass2_date_amount_matches", "pass3_amount_only_matches"):
        found += [(frozenset([m["right"]["source_row"]]), frozenset([m["left"]["source_row"]])) for m in result[key]]
    found += [(frozenset(r["source_row"] for r in g["right_records"]), frozenset(r["source_row"] for r in g["left_records"])) for g in result["grouped_matches"]]
    return found


class StageTests(unittest.TestCase):
    def scenario(self, name):
        return REFERENCE["scenarios"][name]

    def test_open_lines_match_the_bots_engine_on_every_scenario_except_the_documented_ones(self):
        for name, case in REFERENCE["scenarios"].items():
            if name in KNOWN_DIFFERENCES:
                self.assertNotEqual(open_lines(reconcile(case)), case["bots_open"], name)  # still different, and still documented
                continue
            self.assertEqual(open_lines(reconcile(case)), case["bots_open"], name)

    def test_stages_claim_what_the_engine_alone_leaves_open(self):
        for name, stage in (("F_part_payments", "book_entry_many_bank_lines"), ("K_amounts_in_narration", "narration_components"),
                            ("M2_deposit_batch_unitemised", "deposit_batch"), ("V_bulk_party_three_days", "bank_line_many_books"),
                            ("W_part_pay_diff_party", "part_payments")):
            case = self.scenario(name)
            self.assertTrue(open_lines(reconcile(case, stages=False))["bank"] or open_lines(reconcile(case, stages=False))["books"], name)
            result = reconcile(case)
            self.assertIn(stage, result["additional_stages"]["by_stage"], name)

    def test_every_stage_group_adds_up_and_is_marked_for_review(self):
        for name in ("F_part_payments", "K_amounts_in_narration", "M2_deposit_batch_unitemised", "V_bulk_party_three_days"):
            for group in (g for g in reconcile(self.scenario(name))["grouped_matches"] if g.get("stage")):
                self.assertEqual(group["variance"], 0.0, name)
                self.assertTrue(group["confirmation_required"], name)
                self.assertEqual(group["review_status"], "REVIEW_REQUIRED", name)
                self.assertTrue(group["review_reason"] and group["evidence"], name)
                self.assertTrue(group["left_records"] and group["right_records"], name)  # source rows on both sides keep the lineage

    def test_the_bots_rules_that_refuse_a_guess_are_kept(self):
        result = reconcile(self.scenario("M_deposit_batch"))  # a consolidated cheque deposit credit is agreed by total only, never by a search
        self.assertEqual(open_lines(result), {"books": [3, 4, 5], "bank": [3]})
        result = reconcile(self.scenario("X_deposit_party_named"))  # a credit that names a party belongs to the party passes, not the blind search
        self.assertEqual(open_lines(result)["bank"], [3])

    def test_a_cheque_number_pairs_two_receipts_the_engine_cannot_tell_apart(self):
        case = {"bank": [{"date": "2025-04-01", "narr": "OPENING", "ref": "", "amt": 1}, {"date": "2025-04-25", "narr": "CLG/KUMAR/445566/CHQ DEP", "ref": "", "amt": 7000}],
                "books": [{"date": "2025-04-01", "vch": "JV0", "party": "OPEN", "amt": 1}, {"date": "2025-04-05", "vch": "RV1", "party": "KUMAR", "amt": 7000, "chq": "445566"},
                          {"date": "2025-04-06", "vch": "RV2", "party": "OTHER", "amt": 7000, "chq": "778899"}]}
        alone, result = reconcile(case, stages=False), reconcile(case)
        self.assertEqual(open_lines(alone)["books"], [3, 4])
        pair = next(m for m in result["pass1_reference_matches"] if m.get("stage") == "cheque_number")
        self.assertEqual((pair["left"]["source_row"], pair["right"]["source_row"]), (3, 3))
        self.assertTrue(pair["confirmation_required"])  # dates are 20 days apart, so it is a review item, not a clean match
        self.assertEqual(pair["category"], "Date Mismatch")
        self.assertIn("20 day", pair["review_reason"])
        self.assertEqual(open_lines(result), {"books": [4], "bank": []})

    def test_the_summary_counts_stay_consistent_with_the_lists(self):
        result = reconcile(self.scenario("F_part_payments"))
        summary = result["summary"]
        self.assertEqual((summary["unmatched_left"], summary["unmatched_right"]), (len(result["unmatched_left"]), len(result["unmatched_right"])))
        self.assertEqual(summary["grouped_date_total_matches"], len(result["grouped_matches"]))
        self.assertEqual(summary["grouped_left_rows"], sum(g["left_count"] for g in result["grouped_matches"]))
        self.assertNotIn("engine_views", result)

    def test_open_lines_are_described_and_the_proof_balances(self):
        for name in ("Q_bank_only_interest", "P_outstanding_cheque", "I_cheque_returned", "F_part_payments"):
            items = reconcile(self.scenario(name))["additional_stages"]["reconciling_items"]
            self.assertEqual(items["proof"]["unexplained"], 0.0, name)
        classes = lambda name: {i["class"] for i in reconcile(self.scenario(name))["additional_stages"]["reconciling_items"]["bank_only"] + reconcile(self.scenario(name))["additional_stages"]["reconciling_items"]["books_only"]}  # noqa: E731
        self.assertEqual(classes("Q_bank_only_interest"), {"Interest, TDS or similar"})
        self.assertEqual(classes("P_outstanding_cheque"), {"Outstanding at the period end"})
        self.assertEqual(classes("I_cheque_returned"), {"Returned or reversed item"})

    def test_planted_payments_are_recovered_as_well_as_by_the_bots_engine(self):
        planted = REFERENCE["planted"]
        books, bank = rows(planted)
        truth = {(frozenset(b), frozenset(k)): kind for b, k, kind in planted["truth"] if b and k}
        result = reconcile(planted)
        found, extra = defaultdict(int), 0
        for link in set(links(result)):
            if link in truth:
                found[truth[link]] += 1
            else:
                extra += 1
        for kind, total in planted["totals"].items():
            self.assertGreaterEqual(found[kind], planted["genesis_with_stages"].get(kind, 0), kind)  # never worse than when this was recorded
            self.assertGreaterEqual(found[kind], planted["bots_recovered"][kind] - 1, kind)  # and within one of the BOTS engine
        self.assertLessEqual(extra, planted["bots_non_truth_links"] + 2)
        self.assertEqual(result["additional_stages"]["reconciling_items"]["proof"]["unexplained"], 0.0)
        alone = reconcile(planted, stages=False)
        self.assertLess(sum(1 for link in set(links(alone)) if link in truth and truth[link] in ("part", "narr")), sum(planted["totals"][k] for k in ("part", "narr")) // 2)

    def test_a_group_the_stages_cannot_improve_is_left_exactly_as_the_engine_made_it(self):
        golden_book = [{"date": "2026-07-22", "reference": "BATCH1", "narration": "Batch part one", "amount": 100, "source_row": 2},
                       {"date": "2026-07-22", "reference": "BATCH2", "narration": "Batch part two", "amount": 250, "source_row": 3}]
        golden_bank = [{"date": "2026-07-22", "reference": "BULK9", "narration": "Bulk transfer", "amount": 350, "source_row": 2}]
        alone = multi_pass_reconcile([dict(r) for r in golden_book], [dict(r) for r in golden_bank])
        staged = bank_stages.apply(multi_pass_reconcile([dict(r) for r in golden_book], [dict(r) for r in golden_bank], expose_views=True))
        self.assertEqual([g["method"] for g in staged["grouped_matches"]], [g["method"] for g in alone["grouped_matches"]])
        self.assertEqual(staged["additional_stages"]["matches"], 0)
        self.assertEqual(staged["summary"]["unmatched_left"], alone["summary"]["unmatched_left"])

    def test_a_many_to_many_total_that_lumps_unrelated_payments_is_re_examined(self):
        # On the planted data the engine alone makes one group of 2 bank lines and 6 book entries of different payments; the stages take it apart.
        planted = REFERENCE["planted"]
        truth = {(frozenset(b), frozenset(k)) for b, k, kind in planted["truth"] if b and k}
        alone, staged = reconcile(planted, stages=False), reconcile(planted)
        lumped = [g for g in alone["grouped_matches"] if g["right_count"] >= 2 and g["left_count"] >= 2]
        self.assertEqual([(g["right_count"], g["left_count"]) for g in lumped], [(2, 6)])
        self.assertFalse([g for g in staged["grouped_matches"] if g["right_count"] >= 2 and g["left_count"] >= 2])
        rows_banks = {r["source_row"] for r in lumped[0]["right_records"]}
        rows_books = {r["source_row"] for r in lumped[0]["left_records"]}
        after = [(b, k) for b, k in links(staged) if b & rows_banks or k & rows_books]
        self.assertTrue(after and all(link in truth for link in after), after)  # each of those lines now sits with its own partners
        self.assertEqual(staged["additional_stages"]["reconciling_items"]["proof"]["unexplained"], 0.0)


def workbook_bytes(head, entries):
    book = Workbook()
    sheet = book.active
    sheet.append(head)
    for entry in entries:
        sheet.append(list(entry))
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


class StageChatTests(base.PhaseAServer):
    """The whole path: chat request, engine, stages, workbook, download."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        import datetime
        day = datetime.date.fromisoformat
        book = [("2025-04-01", "JV0", "OPENING", "", "", "Opening", 1), ("2025-04-09", "PV10", "ACME LTD", "", "UTR778899001122", "Payment to ACME", -10000),
                ("2025-04-09", "PV40", "RAMESH TRADERS", "", "", "Payment to RAMESH TRADERS", -10000), ("2025-04-12", "RV90", "CASH", "", "", "CASH DEPOSIT (236100+14966+3000)", 254066),
                ("2025-04-10", "RV94", "CUST ONE", "", "", "Receipt CUST ONE", 4000), ("2025-04-12", "RV95", "CUST TWO", "", "", "Receipt CUST TWO", 3500),
                ("2025-04-15", "RV96", "CUST THREE", "", "", "Receipt CUST THREE", 3500), ("2025-04-28", "PV99", "ACME LTD", "654321", "", "Cheque issued ACME", -3000),
                ("2025-04-30", "JV9", "CLOSE", "", "", "Closing", 2)]
        bank = [("2025-04-01", "", "OPENING ACTIVITY", 1), ("2025-04-10", "UTR778899001122", "NEFT/UTR778899001122/ACME LTD", -10000), ("2025-04-10", "", "NEFT/RAMESH TRADERS", -6000),
                ("2025-04-12", "", "NEFT/RAMESH TRADERS", -4000), ("2025-04-11", "", "CASH DEPOSIT A", 236100), ("2025-04-11", "", "CASH DEPOSIT B", 14966),
                ("2025-04-12", "", "CASH DEPOSIT C", 3000), ("2025-04-16", "", "INWARD CLEARING CREDIT", 11000), ("2025-04-29", "", "SMS CHARGES QTR", -118),
                ("2025-04-30", "", "INT CREDIT QTR", 250), ("2025-04-30", "", "CLOSING ACTIVITY", 2)]
        cls.ids = {name: cls.upload(name, workbook_bytes(head, [(day(r[0]),) + tuple(r[1:]) for r in entries])) for name, head, entries in (
            ("bank_book.xlsx", ["Date", "Voucher", "Party Name", "Cheque No", "Reference", "Narration", "Amount"], book),
            ("bank_statement.xlsx", ["Date", "Reference", "Description", "Amount"], bank))}

    def run_chat(self):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": "Reconcile the bank book with the bank statement and prepare the workpaper", "evidence_ids": list(self.ids.values())})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        final = found[-1][1]
        artifact = final["artifacts"][0]
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, artifact["status"]), (200, "READY"))
        return final, load_workbook(io.BytesIO(body))

    def test_the_chat_turn_delivers_the_workbook_with_the_stage_sections_and_a_summary(self):
        final, book = self.run_chat()
        self.assertIn("**Additional matching stages:**", final["content"])
        self.assertEqual(final["reconciliation"]["result"]["additional_stages"]["review_status"], "REVIEW_REQUIRED")
        self.assertIn("Matching stages", book.sheetnames)
        self.assertIn("Reconciling items", book.sheetnames)
        stages = [r for r in book["Matching stages"].iter_rows(values_only=True) if r and str(r[0] or "").startswith("S") and r[8]]
        self.assertGreaterEqual(len(stages), 3)
        self.assertTrue(all(r[8] == "REVIEW_REQUIRED" and r[9] for r in stages))  # review status and reason on every line

    def test_serials_in_the_new_and_old_schedules_link_to_the_right_register_row(self):
        _, book = self.run_chat()
        checked = 0
        for sheet_name, columns in (("Matching stages", (4, 6)), ("Reconciling items", (1,)), ("Groups", (4, 7)), ("Mapped lines", (2, 3))):
            ws = book[sheet_name]
            for row in ws.iter_rows():
                for cell in row:
                    if cell.column in columns and cell.hyperlink is not None and cell.hyperlink.location:
                        target_sheet, target_cell = cell.hyperlink.location.replace("'", "").split("!")
                        serial = book[target_sheet][target_cell].value
                        self.assertEqual(serial, str(cell.value).split(",")[0].strip(), (sheet_name, cell.coordinate))
                        checked += 1
        self.assertGreater(checked, 8)

    def test_the_reconciling_items_sheet_proves_the_difference_and_describes_each_open_line(self):
        _, book = self.run_chat()
        ws = book["Reconciling items"]
        text = {str(r[0]): r for r in ws.iter_rows(values_only=True) if r and r[0]}
        self.assertEqual(text["Left unexplained"][1], "=ROUND(B{}-B{},2)".format(*[n for n, r in enumerate(ws.iter_rows(values_only=True), 1) if r[0] in ("Difference (books less bank)", "Explained")]))
        kinds = {r[5] for r in ws.iter_rows(values_only=True) if r and r[5] and str(r[0]).startswith(("BS", "BB"))}
        self.assertEqual(kinds, {"Bank charge or tax", "Interest, TDS or similar", "Outstanding at the period end"})
        self.assertEqual(text["Explained"][1], "=B{}-B{}+B{}".format(*[n for n, r in enumerate(ws.iter_rows(values_only=True), 1) if r[0] in ("Add: book entries with no bank line", "Less: bank lines with no book entry", "Amount differences inside matched lines and groups")]))


if __name__ == "__main__":
    unittest.main()
