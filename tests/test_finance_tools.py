"""Tests for the GST (GSTR-1 vs 3B, GSTR-2B vs books) and ROU lease tools. Synthetic data only; the model is stubbed to fail if called.

Engine tests compare the Python ports with expected values produced by running the BOTS reference JavaScript (see the
provenance line in tests/fixtures/finance_reference_golden.json). Chat tests go through the real HTTP chat endpoint.
"""

import datetime
import io
import json
import sys
import unittest
from datetime import date
from decimal import Decimal as D
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
import test_phase_b as pb  # noqa: E402
from openpyxl import Workbook, load_workbook  # noqa: E402

from audit_agent.finance import gst, rou  # noqa: E402

GOLDEN = json.loads((Path(__file__).parent / "fixtures" / "finance_reference_golden.json").read_text())


class RouEngineTests(unittest.TestCase):
    def test_schedules_match_the_reference_engine_row_for_row(self):
        checked = 0
        for number, (lease, expected) in enumerate(zip(GOLDEN["rou"]["leases"], GOLDEN["rou"]["expected"]), 1):
            mine = rou.compute(lease)
            self.assertEqual(mine["n"], expected["N"], number)
            self.assertAlmostEqual(mine["initial_liability"], expected["initial"], places=2, msg=number)
            self.assertAlmostEqual(mine["rou_cost"], expected["cost"], places=2, msg=number)
            self.assertEqual(len(mine["rows"]), len(expected["rows"]), number)
            for row, ref in zip(mine["rows"], expected["rows"]):
                self.assertEqual((row["m"], str(row["date"])), (ref[0], ref[1]), number)
                values = [row[k] for k in ("open_liab", "interest", "payment", "close_liab", "open_rou", "dep", "close_rou", "acc_dep", "adjustment", "gain")]
                for a, b in zip(values, ref[2:]):
                    self.assertAlmostEqual(a, b, delta=0.0051, msg=(number, row["m"]))
                    checked += 1
            self.assertEqual(bool(mine["liability_adjustment"]), bool(expected["adj"]), number)
        self.assertGreater(checked, 1000)

    def test_corrected_interest_option_closes_the_liability_at_zero_with_no_negative_interest(self):
        lease = dict(GOLDEN["rou"]["leases"][0], interestAfterPayment=True)
        corrected = rou.compute(lease)
        self.assertEqual(corrected["interest_basis"], "balance after payment")
        self.assertAlmostEqual(corrected["rows"][-1]["close_liab"], 0, delta=0.01)
        self.assertTrue(all(row["interest"] >= 0 for row in corrected["rows"]))
        reference_basis = rou.compute(GOLDEN["rou"]["leases"][0])
        self.assertEqual(reference_basis["interest_basis"], "opening liability")
        self.assertTrue(reference_basis["notes"], "the reference quirk for advance leases must be flagged, not hidden")

    def test_missing_or_impossible_inputs_are_refused_not_guessed(self):
        self.assertEqual(rou.validate({"startDate": "2025-04-01", "endDate": "2028-03-31", "baseRent": 100000, "ibr": 9, "paymentTiming": "advance"}), [])
        problems = rou.validate({"startDate": "2025-04-01", "endDate": "2028-03-31", "ibr": 9})
        self.assertEqual(len(problems), 2)  # the monthly rent and the payment timing are asked for, never assumed
        impossible = rou.compute({"startDate": "2025-04-01", "endDate": "2025-03-01", "baseRent": 100, "ibr": 9, "paymentTiming": "advance"})
        self.assertEqual((impossible.get("error"), impossible["rows"]), ("Invalid tenure", []))


class GstEngineTests(unittest.TestCase):
    def test_invoice_keys_classes_and_gstin_keys_match_the_reference(self):
        cases, expected = GOLDEN["gst"]["cases"], GOLDEN["gst"]["expected"]
        for number, ref in zip(cases["numbers"], expected["keys"]):
            k = gst.invoice_keys(number)
            self.assertEqual([k["raw"], k["punct"], k["noFY"], k["norm"], k["fy"]], ref, number)
        for kind, ref in zip(cases["types"], expected["classes"]):
            self.assertEqual(gst.doc_class(kind), ref, kind)
        for number, ref in zip(cases["gstins"], expected["gstin"]):
            k = gst.gstin_keys(number)
            self.assertEqual([k["full"], k["mod"], k["pan"]], ref, number)

    def test_pair_scores_and_return_status_match_the_reference(self):
        cases, expected = GOLDEN["gst"]["cases"], GOLDEN["gst"]["expected"]

        def invoice(i, n):
            d = date.fromisoformat(i["invDate"]) if i["invDate"] else None
            return gst.Invoice(n, i["gstin"], "", i["invNo"], d, i["invType"], D(str(i.get("taxable", 0))), D(str(i.get("igst", 0))),
                               D(str(i.get("cgst", 0))), D(str(i.get("sgst", 0))), period=i["period"] or None)
        for (books, portal, reliable, remarks), ref in zip(cases["pairs"], expected["scores"]):
            s = gst.score_pair(invoice(books, 1), invoice(portal, 2), remarks or "", reliable)
            self.assertEqual([s["tax"], s["taxable"], s["type"], s["date"], s["invoice"], s["gstin"], s["label"]], ref, (books["invNo"], portal["invNo"]))
        for (taxable, tax, has), ref in zip(cases["status"], expected["status"]):
            self.assertEqual(gst.status_of(D(str(taxable)), D(str(tax)), has), ref, (taxable, tax, has))


def workbook(sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for title, preamble, header, rows in sheets:
        ws = wb.create_sheet(title)
        for line in preamble:
            ws.append(line)
        ws.append(header)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


GSTIN = "29ABCDE1234F1Z5"
RETURN_HEAD = ["GSTIN", "Return period", "Taxable value", "IGST", "CGST", "SGST"]
GSTR3B = workbook([("Summary", [], RETURN_HEAD, [[GSTIN, "Apr 2025", 1000000, 0, 90000, 90000], [GSTIN, "May 2025", 500000, 0, 45000, 45000], [GSTIN, "Jun 2025", 300000, 54000, 0, 0]])])
GSTR1 = workbook([("Summary", [], ["GSTIN", "Period", "Taxable Value", "IGST", "CGST", "SGST"], [[GSTIN, "04-2025", 1000000, 0, 90001, 90000], [GSTIN, "05-2025", 500100, 0, 45000, 45000]])])
HEAD_2B = ["GSTIN of supplier", "Trade/Legal name", "Invoice number", "Invoice type", "Invoice Date", "Invoice Value(₹)", "Place of supply", "Supply Attract Reverse Charge",
           "Taxable Value (₹)", "Integrated Tax(₹)", "Central Tax(₹)", "State/UT Tax(₹)", "Cess(₹)", "GSTR-1/IFF/GSTR-5 Period", "GSTR-1/IFF/GSTR-5 Filing Date", "ITC Availability", "Reason"]
GSTR2B = workbook([("Read me", [], ["Note"], [["Portal read me sheet"]]),
                   ("B2B", [["Goods and Services Tax - GSTR-2B"], ["GSTIN", GSTIN], [], []], HEAD_2B, [
                       ["29AAAAA0000A1Z5", "Vendor A", "inv0001", "Regular", "03-04-2025", 1180, "29", "No", 1000, 0, 90, 90, 0, "Apr-25", "11-05-2025", "Yes", ""],
                       ["29AAAAA0000A1Z5", "Vendor A", "INV/24-25/002", "Regular", "09-04-2025", 2360, "29", "No", 2000, 300, 0, 0, 0, "Apr-25", "11-05-2025", "Yes", ""],
                       ["29CCCCC2222C1Z3", "Vendor B", "B-77", "Regular", "01-05-2025", 590, "29", "No", 500, 90, 0, 0, 0, "May-25", "11-06-2025", "Yes", ""],
                       ["27DDDDD3333D1Z1", "Other Co", "Z1", "Regular", "05-05-2025", 118, "29", "Yes", 100, 18, 0, 0, 0, "May-25", "11-06-2025", "No", "Supplier not filed"]])])
PURCHASES = workbook([("Purchases", [], ["Supplier GSTIN", "Supplier Name", "Invoice No", "Invoice Date", "Taxable Value", "IGST", "CGST", "SGST"], [
    ["29AAAAA0000A1Z5", "Vendor A", "INV-0001", "03-04-2025", 1000, 0, 90, 90], ["29AAAAA0000A1Z5", "Vendor A", "INV/24-25/002", "09-04-2025", 2000, 360, 0, 0],
    ["", "Vendor B", "B-77", "01-05-2025", 500, 90, 0, 0], ["27BBBBB1111B1Z2", "Vendor C", "C9", "02-05-2025", 800, 144, 0, 0], ["29AAAAA0000A1Z5", "Vendor A", "INV-0009", "02-06-2025", 100, 18, 0, 0]])])
LEASES = workbook([("Leases", [], ["Lease name", "Start date", "End date", "Monthly rent", "Escalation %", "Escalation every (months)", "Payment timing", "IBR %", "Initial direct costs", "Lease incentives"], [
    ["Head office", "01-04-2025", "31-03-2028", 100000, 5, 12, "Advance", 9, 20000, 5000], ["Warehouse", "01-07-2025", "30-06-2030", 75500.5, 0, 12, "Arrears", 10.25, 0, 0]])])
LEASE_TEXT = "a lease starting 1 April 2025 for 36 months, rent 100000 a month, IBR 9%, paid in advance"


class FinanceChatTests(base.PhaseAServer):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids = {name: cls.upload(name, data) for name, data in (
            ("GSTR3B_summary.xlsx", GSTR3B), ("GSTR1_summary.xlsx", GSTR1), ("GSTR2B_Apr25.xlsx", GSTR2B), ("Purchase_register.xlsx", PURCHASES),
            ("lease_register.xlsx", LEASES), ("returns_a.xlsx", GSTR3B), ("returns_b.xlsx", GSTR1))}

    def ask(self, prompt, files=(), session_id=None):
        with mock.patch.object(base.OllamaClient, "chat", autospec=True, side_effect=pb.no_model):
            status, _, data = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {
                "prompt": prompt, "evidence_ids": [self.ids[f] for f in files], **({"session_id": session_id} if session_id else {})})
        self.assertEqual(status, 200)
        found = [(b.split("\n")[0][7:], json.loads(b.split("\n")[1][6:])) for b in data.decode().split("\n\n") if b.startswith("event: ")]
        for name, payload in found:
            self.assertEqual(base.events.validate_event(name, payload), [], (name, payload))
        self.last_events = found
        return found[-1][1]

    def open(self, artifact):
        status, headers, body = self.raw("GET", artifact["download_url"])
        self.assertEqual((status, headers.get("Content-Type")), (200, artifact["mime_type"]))
        self.assertEqual(len(body), artifact["size_bytes"])
        return body

    def sheets(self, final, index=0):
        return load_workbook(io.BytesIO(self.open(final["artifacts"][index])))

    def test_gstr1_vs_3b_workbook_follows_the_reference_layout(self):
        final = self.ask("Reconcile GSTR-1 with GSTR-3B and prepare the Excel workpaper", ["GSTR3B_summary.xlsx", "GSTR1_summary.xlsx"])
        self.assertIn(final["status"], ("COMPLETED", "COMPLETED_WITH_WARNINGS"))
        self.assertEqual([(a["file_type"], a["status"]) for a in final["artifacts"]], [("xlsx", "READY")])
        self.assertIn("GSTR-1 vs 3B", self.sheets(final).sheetnames)
        text = "\n".join(str(c) for row in self.sheets(final)["GSTR-1 vs 3B"].iter_rows(max_row=8, values_only=True) for c in row if c is not None)
        self.assertIn(GSTIN, "\n".join(str(c) for row in self.sheets(final)["GSTR-1 vs 3B"].iter_rows(values_only=True) for c in row if c is not None))
        self.assertTrue(text)
        self.assertIn("independent accuracy assessment", final["content"])  # the review caution travels with every finance output
        self.assertTrue(final["finance"])

    def test_ambiguous_return_files_ask_which_is_the_3b_then_resume(self):
        asked = self.ask("Reconcile GSTR-1 with GSTR-3B", ["returns_a.xlsx", "returns_b.xlsx"])
        self.assertEqual(asked["status"], "NEEDS_INPUT")
        self.assertFalse(asked.get("artifacts"))
        done = self.ask("returns_a is the GSTR-3B", ["returns_a.xlsx", "returns_b.xlsx"], asked["session_id"])
        self.assertEqual([a["status"] for a in done["artifacts"]], ["READY"])

    def test_gstr2b_vs_books_makes_two_files_in_one_turn(self):
        final = self.ask("Reconcile GSTR-2B with the purchase register, workpaper in Excel and findings as markdown", ["GSTR2B_Apr25.xlsx", "Purchase_register.xlsx"])
        files = {a["filename"]: a for a in final["artifacts"]}
        self.assertEqual(set(files), {"gstr2b_vs_books_workpaper.xlsx", "gstr2b_vs_books_findings.md"})
        self.assertEqual({a["status"] for a in files.values()}, {"READY"})
        self.assertIn("Reconciliation", self.sheets(final).sheetnames)
        self.assertTrue(self.open(files["gstr2b_vs_books_findings.md"]).decode().strip())

    def test_rou_schedule_from_a_lease_register_has_live_formulas_and_flags_the_advance_basis(self):
        final = self.ask("Prepare the ROU schedule for the leases as at 31 March 2026", ["lease_register.xlsx"])
        self.assertEqual(final["status"], "COMPLETED_WITH_WARNINGS")
        self.assertEqual(final["artifacts"][0]["status"], "READY")
        wb = self.sheets(final)
        self.assertGreaterEqual(len(wb.sheetnames), 3)
        formulas = sum(1 for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str) and c.value.startswith("="))
        self.assertGreater(formulas, 20)
        self.assertIn("forced to nil", final["content"])
        self.assertIn("corrected interest", final["content"])

    def test_rou_from_chat_text_asks_for_what_is_missing_then_resumes(self):
        first = self.ask("Prepare the ROU schedule for a lease starting 1 April 2025 for 36 months, IBR 9%")
        self.assertEqual(first["status"], "NEEDS_INPUT")
        self.assertFalse(first.get("artifacts"))
        second = self.ask("rent 100000 a month, paid in advance", session_id=first["session_id"])
        final = second if second.get("artifacts") else self.ask("31 March 2026", session_id=second["session_id"])
        self.assertEqual(final["artifacts"][0]["status"], "READY")

    def test_rou_word_and_powerpoint_with_corrected_interest_in_one_turn(self):
        final = self.ask(f"Prepare the ROU schedule as at 31 March 2026 for {LEASE_TEXT}, with corrected interest, and give me a Word summary and a PowerPoint")
        self.assertEqual(final["status"], "COMPLETED")
        by_type = {a["file_type"]: a for a in final["artifacts"]}
        self.assertEqual({"docx", "pptx"}, set(by_type))  # only the two formats asked for
        for artifact in by_type.values():
            self.assertEqual(artifact["status"], "READY")
            self.assertTrue(self.open(artifact).startswith(b"PK"))  # a real Office package, downloaded for the same engagement
        self.assertNotIn("forced to nil", final["content"])  # the corrected basis needs no workaround, so no warning
        status, _, _ = self.raw("GET", by_type["docx"]["download_url"], token="client")
        self.assertEqual(status, 403)
        status, _, _ = self.raw("GET", by_type["docx"]["download_url"].replace(self.engagement, self.other))
        self.assertEqual(status, 404)

    def test_missing_columns_are_reported_not_guessed(self):
        self.ids["no_columns.xlsx"] = self.upload("no_columns.xlsx", workbook([("S", [], ["Foo", "Bar"], [[1, 2]])]))
        failure = self.ask("Prepare the ROU schedule for the leases", ["no_columns.xlsx"])
        self.assertEqual((self.last_events[-1][0], failure["code"]), ("error", "missing_columns"))
        self.assertIn("Nothing was produced", failure["message"])
        self.assertNotIn("artifacts", failure)


if __name__ == "__main__":
    unittest.main()
