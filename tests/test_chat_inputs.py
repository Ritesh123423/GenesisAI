"""Facts and tables given in chat: extraction, completeness checks, follow-up questions and the engines they feed. Synthetic data only.

The model is stubbed to fail if it is called: everything here is deterministic. Pasted data is accepted only when every row is
complete; totals are never accepted where rows are needed; every answer says where its inputs came from.
"""

import io
import json
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_finance_tools as tf  # noqa: E402
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from audit_agent.agent import chat_inputs as ci  # noqa: E402
from audit_agent.agent import task_router  # noqa: E402


class ParsingTests(unittest.TestCase):
    def test_amounts_are_read_as_written_and_unreadable_text_is_none(self):
        self.assertEqual(ci.parse_amount("₹1,00,000"), Decimal("100000"))
        self.assertEqual(ci.parse_amount("(500.00)"), Decimal("-500.00"))
        self.assertEqual(ci.parse_amount("2.5 lakh"), Decimal("250000.0"))
        self.assertEqual(ci.parse_amount("10,00,000,"), Decimal("1000000"))
        for text in ("ten thousand", "10000 Dr", "", "abc123", None):
            self.assertIsNone(ci.parse_amount(text), text)

    def test_tables_are_found_in_pipes_tabs_and_commas_and_prose_is_not_a_table(self):
        pipes = "Bank book:\nDate | Narration | Amount\n03-04-2025 | Pay ACME | -10000\n04-04-2025 | Pay BETA | -5000"
        found = ci.find_tables(pipes)
        self.assertEqual((found[0].label, found[0].columns, len(found[0].rows)), ("Bank book", ["Date", "Narration", "Amount"], 2))
        self.assertEqual(len(ci.find_tables("Date\tNarration\tAmount\n03-04-2025\tPay ACME\t-10000")), 1)
        self.assertEqual(len(ci.find_tables("| Date | Amount |\n|---|---|\n| 03-04-2025 | 10 |")), 1)
        self.assertEqual(len(ci.find_tables("Date,Narration,Amount\n03-04-2025,Pay ACME,-10000")), 1)
        self.assertEqual(ci.find_tables("Please reconcile, with care, my bank book and my statement.\nThe rent is 1,00,000, paid monthly."), [])
        two = ci.find_tables("Bank book:\nDate | Amount\n1-4-2025 | 5\n\nBank statement:\nDate | Amount\n2-4-2025 | 5")
        self.assertEqual([t.label for t in two], ["Bank book", "Bank statement"])

    def test_an_instruction_line_is_not_a_table_label_and_the_rows_never_steer_the_routing(self):
        text = "Show the total amount by customer\nDate | Customer | Amount\n01-04-2025 | Reconcile everything LLP | 1000\n02-04-2025 | Bank statement Co | 2000"
        self.assertIsNone(ci.find_tables(text)[0].label)
        plan = task_router.plan(text)
        self.assertNotIn(plan.action, ("reconcile", "gst_1_3b", "gst_2b", "rou"))
        self.assertNotIn("Reconcile everything", plan.prompt)
        self.assertEqual(task_router.plan("Reconcile the bank book with the statement\nDate | Amount\n1-4-2025 | 5").action, "reconcile")

    def test_transaction_tables_must_be_complete_and_readable(self):
        def table(rows, cols=("Date", "Narration", "Amount")):
            return ci.PastedTable(list(cols), rows, "bank")
        self.assertEqual(ci.validate_transactions(table([["03-04-2025", "x", "-5"]]), "bank"), [])
        self.assertIn("no readable date", ci.validate_transactions(table([["soon", "x", "-5"]]), "bank")[0])
        self.assertIn("no readable amount", ci.validate_transactions(table([["03-04-2025", "x", "ten"]]), "bank")[0])
        self.assertIn("sign cannot be read", ci.validate_transactions(table([["03-04-2025", "x", "10 Dr"]]), "bank")[0])
        self.assertIn("no date column", ci.validate_transactions(table([["a", "b"]], ("Narration", "Amount")), "bank")[0])
        self.assertIn("more than 300 rows", ci.validate_transactions(table([["03-04-2025", "x", "1"]] * 301), "bank")[0])
        self.assertIn("only be matched on date and amount", ci.validate_transactions(table([["03-04-2025", "1"]], ("Date", "Amount")), "bank")[0])

    def test_return_invoice_and_lease_tables_are_checked_row_by_row(self):
        returns = ci.PastedTable(["GSTIN", "Period", "Taxable value", "IGST", "CGST", "SGST"], [["29ABCDE1234F1Z5", "Apr 2025", "100", "0", "9", "9"], ["BAD", "Apr 2025", "100", "0", "9", "9"]])
        self.assertIn("row 2: GSTIN is not 15 characters", ci.validate_returns(returns, "3b")[0][0])
        invoices = ci.PastedTable(["Supplier GSTIN", "Invoice number", "Invoice date", "Taxable value", "IGST"], [["29AAAAA0000A1Z5", "INV1", "03-04-2025", "abc", "5"]])
        self.assertIn("taxable value is not a number", ci.validate_invoices(invoices, "g2b")[0])
        leases = ci.PastedTable(["Lease name", "Start date", "End date", "Monthly rent", "IBR %", "Payment timing"], [["HO", "01-04-2025", "31-03-2028", "100000", "9", "sometimes"]])
        self.assertIn("payment timing is not advance or arrears", ci.validate_leases(leases)[0])

    def test_return_figures_in_a_sentence_need_every_value_and_never_split_a_total(self):
        rows, gaps = ci.stated_returns("GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10,00,000, IGST 0, CGST 90,000 and SGST 90,000.")
        self.assertEqual((len(rows), gaps), (1, []))
        self.assertEqual((rows[0]["role"], rows[0]["period"], rows[0]["cgst"]), ("3b", "2025-04", Decimal("90000")))
        rows, gaps = ci.stated_returns("GSTR-1 for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10 lakh and total tax 1.8 lakh")
        self.assertEqual(rows, [])
        self.assertIn("IGST", gaps[0])

    def test_totals_are_recognised_where_rows_are_needed(self):
        self.assertIn("arithmetic on your two numbers", ci.totals_only("bank balance 5,00,000 and book balance 5,20,000", "bank"))
        self.assertIn("invoice by invoice", ci.totals_only("ITC per 2B is 5,00,000 and per books 5,20,000", "gst_2b"))
        self.assertIsNone(ci.totals_only("please reconcile my bank", "bank"))


class LeaseFactTests(unittest.TestCase):
    def facts(self, text, inputs=None, asked=None):
        inputs = inputs or ci.Inputs()
        notes, ambiguities = ci.lease_facts(text, inputs, "message 1", asked)
        return inputs, notes, ambiguities

    def test_only_what_is_written_is_recorded_with_its_origin(self):
        inputs, _, _ = self.facts("Lease from 1 April 2025 for 36 months, IBR 9%")
        self.assertEqual(sorted(inputs.facts), ["end_or_term", "ibr", "start"])
        self.assertTrue(all(f["origin"] == ci.USER and f["source"] == "message 1" for f in inputs.facts.values()))
        self.assertEqual(ci.lease_missing(inputs), ["rent", "timing"])

    def test_a_rent_without_a_period_is_asked_about_and_a_yearly_rent_is_divided_visibly(self):
        inputs, _, _ = self.facts("rent 100000")
        self.assertIn("rent_unqualified", ci.lease_missing(inputs))
        self.assertIn("per month, per quarter or per year", ci.question_for(["rent_unqualified"], inputs))
        _, notes, _ = self.facts("yearly", inputs, ["rent_unqualified"])
        self.assertEqual(inputs.value("rent"), 8333.33)
        self.assertIn("divided by 12", notes[0])
        yearly, notes, _ = self.facts("rent of 12,00,000 a year")
        self.assertEqual(yearly.value("rent"), 100000.0)

    def test_two_values_in_one_message_are_ambiguous_and_nothing_is_chosen(self):
        inputs, _, ambiguities = self.facts("IBR 9% and later IBR 10%, rent 100000 a month")
        self.assertIn("IBR", ambiguities[0])
        self.assertIsNone(inputs.value("ibr"))

    def test_a_later_message_that_contradicts_an_earlier_one_is_a_conflict_not_an_overwrite(self):
        inputs, _, _ = self.facts("IBR 9%")
        ci.lease_facts("IBR 10%", inputs, "message 2")
        self.assertEqual(inputs.conflicts, {"ibr": [9.0, 10.0]})
        self.assertEqual(inputs.value("ibr"), 9.0)

    def test_bare_answers_to_a_single_question_are_typed(self):
        for asked, reply, field, expected in (("ibr", "9.5%", "ibr", 9.5), ("timing", "in arrears", "timing", "arrears"), ("start", "1 April 2025", "start", "2025-04-01"),
                                              ("end_or_term", "3 years", "end_or_term", {"tenureMonths": 36})):
            inputs, _, _ = self.facts(reply, asked=[asked])
            self.assertEqual(inputs.value(field), expected, asked)
        inputs, _, _ = self.facts("hello there", asked=["ibr"])
        self.assertIsNone(inputs.value("ibr"))

    def test_the_state_is_plain_json_that_round_trips(self):
        inputs, _, _ = self.facts("Lease from 1 April 2025 for 36 months, IBR 9%, rent 100000 a month, advance")
        again = ci.Inputs.from_json(json.loads(json.dumps(inputs.to_json())))
        self.assertEqual(ci.lease_from_inputs(again), ci.lease_from_inputs(inputs))
        self.assertEqual(ci.lease_missing(again), [])


BANK_BOOK = "Bank book:\nDate | Voucher | Narration | Amount\n03-04-2025 | PV1 | Payment ACME LTD | -10000\n04-04-2025 | PV2 | Payment BETA PAINTS | -5000\n09-04-2025 | PV3 | Receipt GAMMA | 7000"
BANK_STMT = "Bank statement:\nDate | Description | Amount\n04-04-2025 | NEFT ACME LTD | -10000\n05-04-2025 | NEFT BETA PAINTS | -5000\n10-04-2025 | NEFT GAMMA | 7000\n11-04-2025 | SMS CHARGES | -118"
G3 = "GSTR-3B:\nGSTIN | Return period | Taxable value | IGST | CGST | SGST\n29ABCDE1234F1Z5 | Apr 2025 | 1000000 | 0 | 90000 | 90000\n29ABCDE1234F1Z5 | May 2025 | 500000 | 0 | 45000 | 45000"
G1 = "GSTR-1:\nGSTIN | Period | Taxable value | IGST | CGST | SGST\n29ABCDE1234F1Z5 | 04-2025 | 1000000 | 0 | 90001 | 90000\n29ABCDE1234F1Z5 | 05-2025 | 500100 | 0 | 45000 | 45000"
G2B = "GSTR-2B:\nSupplier GSTIN | Invoice number | Invoice date | Taxable value | IGST | CGST | SGST\n29AAAAA0000A1Z5 | INV-0001 | 03-04-2025 | 1000 | 0 | 90 | 90\n29CCCCC2222C1Z3 | B-77 | 01-05-2025 | 500 | 90 | 0 | 0"
REGISTER = ("Purchase register:\nSupplier GSTIN | Invoice number | Invoice date | Taxable value | IGST | CGST | SGST\n29AAAAA0000A1Z5 | INV0001 | 03-04-2025 | 1000 | 0 | 90 | 90\n"
            "29CCCCC2222C1Z3 | B-77 | 01-05-2025 | 500 | 90 | 0 | 0\n27BBBBB1111B1Z2 | C9 | 02-05-2025 | 800 | 144 | 0 | 0")
LEASES = "Lease register:\nLease name | Start date | End date | Monthly rent | IBR % | Payment timing\nHead office | 01-04-2025 | 31-03-2028 | 100000 | 9 | Advance\nWarehouse | 01-07-2025 | 30-06-2030 | 75500.5 | 10.25 | Arrears"
SALES = "Date | Customer | Amount\n01-04-2025 | ACME | 1000\n02-04-2025 | BETA | 2500\n03-04-2025 | ACME | 1500\n04-04-2025 | GAMMA | 700"


class ChatInputTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.files = {name: cls.upload(name, data) for name, data in (("GSTR3B_summary.xlsx", tf.GSTR3B), ("GSTR1_summary.xlsx", tf.GSTR1))}

    def ask(self, prompt, session_id=None, files=()):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.files[f] for f in files], **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        self.events = found
        return found[-1][1]

    def book(self, final, index=0):
        artifact = final["artifacts"][index]
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, artifact["status"]), (200, "READY"))
        return artifact, load_workbook(io.BytesIO(body)) if artifact["file_type"] == "xlsx" else body

    # ------------------------------------------------------------------ ROU
    def test_lease_terms_stated_over_several_messages_are_typed_and_the_origin_is_kept(self):
        first = self.ask("Prepare the ROU schedule for a lease starting 1 April 2025 for 36 months, IBR 9%, rent 100000")
        self.assertEqual(first["status"], "NEEDS_INPUT")
        self.assertIn("per month, per quarter or per year", first["content"])
        self.assertIn("So far, from your messages", first["content"])
        self.assertFalse(first.get("artifacts"))
        self.assertIn("No file has been created yet", first["content"])
        second = self.ask("per month, paid in advance", first["session_id"])
        self.assertEqual(second["clarification"]["field"], "reporting_date")
        done = self.ask("31 March 2026", first["session_id"])
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        self.assertIn("details you stated in chat", done["content"])
        self.assertEqual({o["origin"] for o in done["finance"]["inputs"]}, {ci.USER})
        _, wb = self.book(done)
        notes = {r[0]: r[1] for r in wb["Source files"].iter_rows(values_only=True) if r[0]}
        self.assertIn("Stated in chat (not uploaded evidence)", notes["Lease terms"])

    def test_a_yearly_rent_is_converted_visibly_and_two_ibr_values_are_never_chosen(self):
        done = self.ask("Prepare the ROU schedule as at 31 March 2026: lease from 1 April 2025 for 36 months, rent 12,00,000 a year, IBR 9%, advance")
        self.assertEqual(done["status"], "COMPLETED_WITH_WARNINGS")
        self.assertIn("divided by 12", " ".join(done["finance"]["assumptions"]))
        ambiguous = self.ask("Prepare the ROU schedule: lease from 1 April 2025 for 36 months, IBR 9% and later IBR 10%, rent 100000 a month in advance, as at 31 March 2026")
        self.assertEqual(ambiguous["status"], "NEEDS_INPUT")
        self.assertIn("I have not chosen one", ambiguous["content"])
        self.assertFalse(ambiguous.get("artifacts"))
        chosen = self.ask("10", ambiguous["session_id"])
        self.assertEqual(chosen["artifacts"][0]["status"], "READY")

    def test_a_reply_that_does_not_answer_is_a_new_request_and_a_new_session_has_no_memory(self):
        first = self.ask("Prepare the ROU schedule for a lease starting 1 April 2025 for 36 months, IBR 9%")
        elsewhere = self.ask("rent 100000 a month, paid in advance")  # a new session: nothing is carried over
        self.assertFalse(elsewhere.get("artifacts"))
        self.assertNotEqual(elsewhere["session_id"], first["session_id"])
        unrelated = self.ask("What does the loan agreement say about fees?", first["session_id"])
        self.assertNotIn("I still need", unrelated.get("content", ""))

    def test_a_pasted_lease_register_runs_the_engine_with_every_row_and_an_incomplete_one_is_refused(self):
        done = self.ask("Prepare the ROU schedule for these leases as at 31 March 2026\n" + LEASES)
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        self.assertIn("a table pasted in chat", done["content"])
        _, wb = self.book(done)
        self.assertEqual(sum(1 for n in wb.sheetnames if n.startswith("Sch ")), 2)
        refused = self.ask("Prepare the ROU schedule for these leases as at 31 March 2026\n" + LEASES.replace("Advance", "sometimes"))
        self.assertEqual(refused["status"], "NEEDS_INPUT")
        self.assertIn("payment timing is not advance or arrears", refused["content"])
        self.assertIn("I have not filled in or guessed any value", refused["content"])
        self.assertFalse(refused.get("artifacts"))

    # ------------------------------------------------------------------ Bank vs Books
    def test_pasted_bank_book_and_statement_are_reconciled_by_the_existing_engine_and_the_origin_is_recorded(self):
        final = self.ask("Reconcile the bank book with the bank statement and give me the Excel workpaper\n" + BANK_BOOK + "\n\n" + BANK_STMT)
        self.assertEqual(final["status"], "COMPLETED")
        self.assertEqual([t["tool"] for t in (e[1] for e in self.events if e[0] == "tool_result")][:3], ["read_pasted_table", "read_pasted_table", "multi_pass_reconcile"])
        result = final["reconciliation"]["result"]
        self.assertEqual({o["origin"] for o in result["input_origin"]}, {"pasted_table"})
        self.assertEqual(sorted(o["rows"] for o in result["input_origin"]), [3, 4])
        self.assertIn("pasted in chat", final["content"])
        self.assertIn("review candidates", final["content"])  # uncertain matches keep their review treatment
        artifact, wb = self.book(final)
        self.assertEqual(artifact["lineage"]["evidence_ids"], [])  # a pasted table is not evidence in the register
        readme = {r[0]: r[1] for r in wb["Read Me"].iter_rows(min_row=8, max_row=13, values_only=True)}
        self.assertEqual((readme["Book source"], readme["Bank statement source"]), ("Bank book (pasted in chat)", "Bank statement (pasted in chat)"))
        self.assertIn("BS4", [r[0] for r in wb["Bank vs Books"].iter_rows(min_row=3, values_only=True)])

    def test_a_pasted_table_waits_for_its_counterpart_in_the_same_session_only(self):
        first = self.ask("Reconcile the bank book with the bank statement and give me the Excel workpaper\n" + BANK_BOOK)
        self.assertEqual(first["status"], "NEEDS_INPUT")
        self.assertIn("I still need the bank statement", first["content"])
        self.assertIn("No file has been created yet", first["content"])
        done = self.ask(BANK_STMT, first["session_id"])
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        alone = self.ask("Reconcile the bank book with the bank statement\n" + BANK_STMT)  # another session never saw the book
        self.assertEqual(alone["status"], "NEEDS_INPUT")
        self.assertFalse(alone.get("artifacts"))

    def test_incomplete_rows_totals_and_mixed_sources_are_refused_with_no_file(self):
        broken = BANK_BOOK.replace("-5000", "five thousand")
        refused = self.ask("Reconcile the bank book with the bank statement\n" + broken + "\n\n" + BANK_STMT)
        self.assertEqual(refused["status"], "NEEDS_INPUT")
        self.assertIn("row 2: no readable amount", refused["content"])
        self.assertFalse(refused.get("artifacts"))
        totals = self.ask("Reconcile bank: bank balance is 5,00,000 and book balance is 5,20,000, give me the workpaper")
        self.assertIn("cannot be reconciled", totals["content"])
        self.assertIn("20,000.00", totals["content"])
        self.assertIn("No file has been created", totals["content"])
        self.assertFalse(totals.get("artifacts"))
        mixed = self.ask("Reconcile the bank book with the bank statement\n" + BANK_STMT, files=("GSTR3B_summary.xlsx",))
        self.assertEqual(mixed["status"], "NEEDS_INPUT")
        self.assertFalse(mixed.get("artifacts"))

    def test_roles_are_asked_when_the_labels_do_not_say_and_never_guessed(self):
        unlabelled = "Date | Amount | Reference\n03-04-2025 | -10000 | A1\n\nDate | Amount | Reference\n04-04-2025 | -10000 | A1"
        asked = self.ask("Reconcile the bank book with the bank statement\n" + unlabelled)
        self.assertEqual(asked["clarification"]["field"], "table_roles")
        done = self.ask("the first is the bank book and the second is the statement", asked["session_id"])
        self.assertEqual(done["status"], "COMPLETED")

    # ------------------------------------------------------------------ GST
    def test_pasted_gstr1_and_gstr3b_tables_and_figures_written_in_the_sentence(self):
        done = self.ask("Reconcile GSTR-1 with GSTR-3B and give me the Excel workpaper\n" + G3 + "\n\n" + G1)
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        self.assertIn("not invoices", done["content"])
        self.assertEqual({o["origin"] for o in done["finance"]["inputs"]}, {"pasted_table"})
        self.assertEqual(done["finance"]["summary"]["counts"]["Tax Matched - Taxable Difference"], 1)
        _, wb = self.book(done)
        sources = " ".join(str(c) for r in wb["Source files"].iter_rows(values_only=True) for c in r if c)
        self.assertIn("Pasted table", sources)
        stated = self.ask("Reconcile GSTR-1 with GSTR-3B. GSTR-3B for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10,00,000, IGST 0, CGST 90,000, SGST 90,000. "
                          "GSTR-1 for April 2025 GSTIN 29ABCDE1234F1Z5: taxable value 10,00,000, IGST 0, CGST 90,000, SGST 90,000")
        self.assertEqual(stated["artifacts"][0]["status"], "READY")
        self.assertEqual({o["origin"] for o in stated["finance"]["inputs"]}, {ci.USER})
        self.assertIn("figures you wrote in chat", stated["content"])

    def test_gst_totals_without_gstin_month_and_tax_heads_are_not_a_reconciliation(self):
        final = self.ask("Reconcile GSTR-1 with GSTR-3B: GSTR-1 shows taxable value 10 lakh and GSTR-3B shows 9.5 lakh for April, give me the workpaper")
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertIn("GSTIN, the month, the taxable value, IGST, CGST and SGST", final["content"])
        self.assertIn("No file has been created yet", final["content"])
        self.assertFalse(final.get("artifacts"))

    def test_a_missing_gst_counterpart_is_carried_in_the_session_then_files_can_replace_pasted_data(self):
        first = self.ask("Reconcile GSTR-1 with GSTR-3B\n" + G3)
        self.assertIn("I still need the GSTR-1", first["content"])
        done = self.ask(G1, first["session_id"])
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        bad = self.ask("Reconcile GSTR-1 with GSTR-3B\n" + G3.replace("29ABCDE1234F1Z5", "BAD"))
        self.assertIn("GSTIN is not 15 characters", bad["content"])
        attached = self.ask("here are the files", bad["session_id"], files=("GSTR3B_summary.xlsx", "GSTR1_summary.xlsx"))
        self.assertEqual(attached["artifacts"][0]["status"], "READY")
        self.assertEqual({o["origin"] for o in attached["finance"]["inputs"]}, {ci.EVIDENCE})

    def test_one_return_attached_and_the_other_pasted_keeps_each_origin(self):
        done = self.ask("Reconcile GSTR-1 with GSTR-3B\n" + G1, files=("GSTR3B_summary.xlsx",))
        self.assertEqual(done["artifacts"][0]["status"], "READY")
        self.assertEqual({o["origin"] for o in done["finance"]["inputs"]}, {ci.EVIDENCE, ci.PASTED})
        self.assertIn("uploaded evidence (GSTR3B_summary", done["content"])
        self.assertIn("a table pasted in chat (GSTR-1", done["content"])

    def test_pasted_gstr2b_and_register_make_two_files_and_totals_are_refused(self):
        final = self.ask("Reconcile GSTR-2B with the purchase register, workpaper in Excel and findings as markdown\n" + G2B + "\n\n" + REGISTER)
        self.assertEqual(sorted(a["filename"] for a in final["artifacts"]), ["gstr2b_vs_books_findings.md", "gstr2b_vs_books_workpaper.xlsx"])
        self.assertEqual({a["status"] for a in final["artifacts"]}, {"READY"})
        self.assertEqual(final["finance"]["summary"]["counts"], {"Absolute Match": 1, "Potential Match": 1, "Mismatch": 0})
        self.assertIn("1** in Books only", final["content"])
        totals = self.ask("Reconcile GSTR-2B with the purchase register: ITC per 2B is 5,00,000 and per books 5,20,000")
        self.assertIn("invoice by invoice", totals["content"])
        self.assertFalse(totals.get("artifacts"))
        short = self.ask("Reconcile GSTR-2B with the purchase register\n" + G2B.replace("03-04-2025", "someday") + "\n\n" + REGISTER)
        self.assertIn("invoice date not readable", short["content"])

    # ------------------------------------------------------------------ dataset analysis
    def test_a_pasted_table_is_analysed_by_the_existing_procedures_and_stored_as_a_pasted_dataset(self):
        final = self.ask("Show the total amount by customer and give me a Word report\n" + SALES)
        self.assertEqual(final["artifacts"][0]["file_type"], "docx")
        self.assertIn("ACME", final["content"])
        self.assertIn("not uploaded evidence", final["content"])
        self.assertEqual(final["input_origin"][0]["origin"], "pasted_table")
        dataset_id = final["analysis"]["sources"][0]["dataset_id"]
        status, detail = self.call("GET", f"/api/engagements/{self.engagement}/data/datasets/{dataset_id}")
        self.assertEqual((status, detail["dataset"]["kind"], detail["dataset"]["evidence_id"]), (200, "pasted", None))
        self.assertEqual(detail["lineage"][0]["origin"], "pasted_table")
        self.assertEqual(self.call("GET", f"/api/engagements/{self.other}/data/datasets/{dataset_id}")[0], 404)
        duplicates = self.ask("Find duplicate rows in this table\n" + SALES + "\n01-04-2025 | ACME | 1000")
        self.assertIn("repeat", duplicates["content"].lower())

    def test_an_ambiguous_pasted_analysis_asks_and_the_answer_continues_in_the_session(self):
        table = "Date | Customer | Net | Gross\n01-04-2025 | ACME | 1000 | 1180\n02-04-2025 | BETA | 2500 | 2950\n03-04-2025 | ACME | 1500 | 1770"
        asked = self.ask("Show the total by customer\n" + table)
        self.assertEqual((asked["status"], asked["clarification"]["field"], asked["clarification"]["options"]), ("NEEDS_INPUT", "measure", ["Net", "Gross"]))
        done = self.ask("Net", asked["session_id"])
        self.assertIn("Grouped **Net** by **Customer**", done["content"])
        self.assertIn("pasted in this chat", done["content"])
        self.assertEqual(done["input_origin"][0]["origin"], "pasted_table")
        elsewhere = self.ask("Net")  # a new session did not keep the question or the table
        self.assertNotIn("Grouped", elsewhere.get("content", ""))

    def test_one_row_or_oversized_pasted_tables_are_not_analysed(self):
        final = self.ask("Show the total amount by customer\nDate | Customer | Amount\n01-04-2025 | ACME | 1000")
        self.assertEqual(final["status"], "NEEDS_INPUT")
        self.assertIn("at least two rows", final["content"])
        self.assertFalse(final.get("artifacts"))


if __name__ == "__main__":
    unittest.main()
