"""TDS deducted against the rate and the limit of the law, party by party, without the model.

All parties are made up. The expected figures were worked out by hand from the rows written here and the rates of the sections (194C 1% and 2%,
194H 2%, 194I 2% and 10%, 194J 2% and 10%, 194Q 0.1% on the part above fifty lakh), not with the program. Payments to directors, interest,
the sources of the law and what follows from a shortfall are in test_tds_directors_and_interest.py."""

import io
import json
import re
import shutil
import sys
import tempfile
import unittest
from datetime import date as D
from pathlib import Path

sys.path[:0] = [str(Path(__file__).parent)]
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book  # noqa: E402

from audit_agent.agent import task_router  # noqa: E402
from audit_agent.workpapers import full_review, tds  # noqa: E402
from audit_agent.workpapers.procedures import Absent  # noqa: E402
from audit_agent.workpapers.readers import Inputs, period_end_in  # noqa: E402

HEADS = ["Date", "Party", "PAN", "Nature of payment", "Amount", "TDS deducted"]
PERSON, FIRM, COMPANY = "ABCPR1234K", "AABFB1234K", "AABCM1234K"      # the fourth letter says what the payee is
COLUMNS = ["party", "section", "for", "count", "paid", "on", "rate", "due", "held", "short", "result"]


def check(rows, title="Expenses for the year ended 31 March 2026", heads=HEADS, name="expenses.xlsx", **sheets):
    """The check on one made-up workbook: (the result, {party: its line})."""
    folder = Path(tempfile.mkdtemp())
    try:
        (folder / name).write_bytes(book(**(sheets or {"Expenses": [["Asha Traders Pvt Ltd"], [title], heads, *rows]})))
        data = Inputs(str(folder))
        data.request = ""
        found = next((p for p in (tds.tds_review(t, data) for t in data.tables) if p), None)
        return found, {r[0]: dict(zip(COLUMNS, r)) for r in found.rows} if found else {}
    finally:
        shutil.rmtree(folder)


class RatesAndLimits(unittest.TestCase):
    def one(self, *rows, **kw):
        found, lines = check([*rows, [D(2025, 6, 30), "Tea Stall", "", "Refreshments", 900, 0], [D(2025, 7, 1), "City Power", "", "Electricity", 7000, 0]], **kw)
        self.assertEqual(len(lines), 1, lines)
        return found, next(iter(lines.values()))

    def test_professional_fees_at_ten_percent(self):
        found, line = self.one([D(2025, 5, 5), "Mehta Consultants", COMPANY, "Consultancy charges", 80000, 1600])
        self.assertEqual((line["section"], line["due"], line["held"], line["short"]), ("194J(b)", 8000, 1600, 6400))
        self.assertIn("Mehta Consultants (194J(b), professional services): TDS of 1,600.00 deducted, 8,000.00 due at 10% on 80,000.00", found.findings[0])

    def test_technical_services_carry_two_percent(self):
        _, line = self.one([D(2025, 5, 5), "Mehta Systems", COMPANY, "Technical services", 80000, 1600])
        self.assertEqual((line["section"], line["due"], line["short"], line["result"][:8]), ("194J(a)", 1600, None, "In order"))

    def test_nothing_is_due_at_the_limit_and_all_of_it_above(self):
        for paid, due in ((50000, None), (50001, 5000.1)):
            _, line = self.one([D(2025, 5, 5), "Mehta Consultants", COMPANY, "Audit fees", paid, 0])
            self.assertEqual(line["due"], due, paid)

    def test_the_limit_of_a_year_takes_the_payments_together(self):
        _, line = self.one([D(2025, 5, 5), "Rao Legal", PERSON, "Legal fees", 30000, 0], [D(2026, 1, 5), "Rao Legal", PERSON, "Legal fees", 30000, 3000])
        self.assertEqual((line["paid"], line["due"], line["held"], line["short"]), (60000, 6000, 3000, 3000))

    def test_each_year_has_its_own_limit(self):
        found, lines = check([[D(2025, 3, 5), "Rao Legal", PERSON, "Legal fees", 28000, 0], [D(2025, 4, 5), "Rao Legal", PERSON, "Legal fees", 45000, 0], [D(2025, 4, 6), "Tea Stall", "", "Tea", 10, 0]])
        self.assertEqual([r[7] for r in found.rows], [None, None])               # 73,000 in all, in two years: below 30,000 and below 50,000
        self.assertEqual(found.findings, [])

    def test_contractors_single_payment_and_year(self):
        _, line = self.one([D(2025, 6, 6), "Bharat Builders", FIRM, "Civil contract work", 25000, 0], [D(2025, 7, 6), "Bharat Builders", FIRM, "Civil contract work", 45000, 900])
        self.assertEqual((line["paid"], line["on"], line["due"], line["short"]), (70000, 45000, 900, None))    # only the payment above 30,000
        _, line = self.one(*([D(2025, m, 6), "Bharat Builders", FIRM, "Civil contract work", 25000, 0] for m in range(5, 10)))
        self.assertEqual((line["on"], line["due"], line["short"]), (125000, 2500, 2500))                      # above 1,00,000 in the year: all of them

    def test_an_individual_contractor_carries_one_percent(self):
        for pan, due in ((PERSON, 500), ("ABCHR1234K", 500), (FIRM, 1000), (COMPANY, 1000)):
            _, line = self.one([D(2025, 8, 7), "Ravi Kumar", pan, "Labour charges", 50000, 500])
            self.assertEqual(line["due"], due, pan)

    def test_a_payee_the_file_says_nothing_about_is_asked_for(self):
        heads = ["Date", "Party", "Nature of payment", "Amount", "TDS deducted"]
        rest = [[D(2025, 8, 7), "Tea Stall", "Tea", 10, 0], [D(2025, 8, 8), "Tea Stall", "Tea", 10, 0]]
        found, lines = check([[D(2025, 8, 7), "Ravi Services", "Labour charges", 50000, 500], *rest], heads=heads)
        self.assertIsNone(lines["Ravi Services"]["short"])
        self.assertRegex(found.findings[0], r"^To confirm, Ravi Services .*1% for an individual or HUF or 2% for any other payee")
        found, lines = check([[D(2025, 8, 7), "Ravi Services", "Labour charges", 50000, 300], *rest], heads=heads)
        self.assertEqual(lines["Ravi Services"]["short"], 200)                                                # below both rates
        found, lines = check([[D(2025, 8, 7), "Ravi Services Pvt Ltd", "Labour charges", 50000, 500], *rest], heads=heads)
        self.assertEqual(lines["Ravi Services Pvt Ltd"]["short"], 500)

    def test_rent_has_a_limit_for_each_month(self):
        _, line = self.one(*([D(2025, m, 1), "Om Properties", COMPANY, "Office rent", 45000, 0] for m in range(4, 13)))
        self.assertEqual((line["paid"], line["due"], line["result"][:15]), (405000, None, "Below the limit"))
        _, line = self.one([D(2025, 9, 1), "Shree Estates", COMPANY, "Godown rent", 70000, 7000], [D(2025, 10, 1), "Shree Estates", COMPANY, "Godown rent", 70000, 0], [D(2025, 11, 1), "Shree Estates", COMPANY, "Godown rent", 20000, 0])
        self.assertEqual((line["on"], line["due"], line["held"], line["short"]), (140000, 14000, 7000, 7000))
        _, line = self.one([D(2025, 9, 1), "Shree Estates", COMPANY, "Generator hire", 70000, 1400])
        self.assertEqual((line["section"], line["short"]), ("194I(a)", None))

    def test_rent_for_several_months_in_one_line(self):
        heads = ["Landlord", "Property", "Monthly Rent", "Months", "Rent Paid", "TDS Deducted", "Lease Ends On"]
        found, lines = check([["Om Properties Pvt Ltd", "Godown", 45000, 12, 540000, 0, D(2028, 3, 31)], ["Shree Estates Pvt Ltd", "Office", 60000, 6, 360000, 18000, D(2027, 9, 30)], ["Rao Homes Pvt Ltd", "Guest house", 5000, 12, 60000, 0, D(2027, 9, 30)]],
                             title="Rent paid from 1 April 2025 to 31 March 2026", heads=heads, name="rent.xlsx")
        self.assertEqual({k: (v["paid"], v["due"], v["short"]) for k, v in lines.items()},
                         {"Om Properties Pvt Ltd": (540000, None, None), "Shree Estates Pvt Ltd": (360000, 36000, 18000), "Rao Homes Pvt Ltd": (60000, None, None)})
        self.assertEqual(found.unable, {})                                    # the day a lease ends is not the day of a payment

    def test_the_year_before_had_a_yearly_limit_for_rent(self):
        _, line = self.one(*([D(2024, m, 1), "Om Properties", COMPANY, "Office rent", 45000, 0] for m in range(4, 10)))
        self.assertEqual((line["paid"], line["due"]), (270000, 27000))

    def test_commission_changed_its_rate_within_a_year(self):
        _, line = self.one([D(2024, 9, 30), "Nita Shah", PERSON, "Commission on sales", 10000, 500], [D(2024, 10, 1), "Nita Shah", PERSON, "Brokerage", 10000, 200])
        self.assertEqual((line["section"], line["due"], line["short"]), ("194H", 700, None))
        _, line = self.one([D(2025, 10, 1), "Nita Shah", PERSON, "Commission on sales", 20000, 0])
        self.assertIsNone(line["due"])

    def test_goods_only_on_the_part_above_fifty_lakh_and_only_if(self):
        found, line = self.one([D(2025, 11, 4), "Steel Mart Ltd", COMPANY, "Purchase of raw material", 4000000, 0], [D(2025, 12, 4), "Steel Mart Ltd", COMPANY, "Purchase of raw material", 2000000, 0])
        self.assertEqual((line["paid"], line["on"], line["due"], line["short"]), (6000000, 1000000, 1000, 1000))
        self.assertIn("if the client's turnover in the year before was above Rs 10 crore", found.findings[0])

    def test_without_a_pan_twenty_percent(self):
        for pan in ("", "PANNOTAVBL", "ABCDE12"):
            found, line = self.one([D(2025, 10, 3), "Verma Brokers", pan, "Commission on sales", 30000, 600], [D(2025, 10, 3), "Rao Legal", PERSON, "Tea", 10, 0])
            self.assertEqual((line["due"], line["short"]), (6000, 5400), pan)
            self.assertIn("section 206AA", found.findings[0])
        _, line = self.one([D(2025, 10, 3), "Verma Brokers", "", "Commission on sales", 3000, 0], [D(2025, 10, 3), "Rao Legal", PERSON, "Tea", 10, 0])
        self.assertIsNone(line["due"])                                                                         # below the limit nothing is due, PAN or not

    def test_a_pan_is_taken_from_the_gstin(self):
        found, lines = check([[D(2025, 8, 7), "Ravi Kumar", "27ABCPR1234K1Z5", "Labour charges", 50000, 500], [D(2025, 8, 8), "Tea Stall", "", "Tea", 10, 0], [D(2025, 8, 9), "Tea Stall", "", "Tea", 10, 0]],
                             heads=["Date", "Party", "GSTIN", "Nature of payment", "Amount", "TDS deducted"])
        self.assertEqual((lines["Ravi Kumar"]["due"], lines["Ravi Kumar"]["short"]), (500, None))

    def test_the_year_of_the_new_act(self):
        found, line = self.one([D(2026, 5, 5), "Mehta Consultants", COMPANY, "Consultancy charges", 80000, 1600], title="Expenses for the year ending 31 March 2027")
        self.assertEqual((line["due"], line["short"]), (8000, 6400))
        self.assertIn("393(1)", line["section"])
        self.assertIn("Income-tax Act 2025", found.basis)


class LowerRates(unittest.TestCase):
    HEADS = [*HEADS, "Lower deduction certificate (sec 197)"]

    def one(self, certificate, held, nature="Consultancy charges", heads=None):
        found, lines = check([[D(2025, 5, 5), "Mehta Consultants", COMPANY, nature, 200000, held, certificate], [D(2025, 5, 6), "Rao Legal", PERSON, "Legal fees", 60000, 6000, "Nil"], [D(2025, 5, 7), "Tea Stall", "", "Tea", 10, 0, ""]],
                             heads=heads or self.HEADS)
        self.assertIsNone(lines["Rao Legal"]["short"])
        return found, lines["Mehta Consultants"]

    def test_a_certificate_with_its_rate(self):
        for certificate in ("AB123456 @ 2%", 2, "2 %"):
            found, line = self.one(certificate, 4000)
            self.assertEqual((line["due"], line["short"], found.findings), (4000, None, []), certificate)
            self.assertIn("certificate (2%) is to be seen", line["result"])
            _, line = self.one(certificate, 1000)
            self.assertEqual((line["due"], line["short"]), (4000, 3000), certificate)

    def test_a_rate_kept_by_excel_as_a_fraction(self):
        _, line = self.one(0.005, 1000)
        self.assertEqual((line["due"], line["short"]), (1000, None))

    def test_a_certificate_without_its_rate_is_looked_at_by_the_auditor(self):
        found, line = self.one("Yes", 4000)
        self.assertIsNone(line["short"])
        self.assertRegex(found.findings[0], r"^To confirm, Mehta Consultants .*lower-rate certificate is named \(Yes\) without its rate")
        _, line = self.one("No", 4000)
        self.assertEqual(line["short"], 16000)

    def test_a_transporter_with_and_without_a_declaration(self):
        heads = [*HEADS, "44AE declaration"]
        _, line = self.one("Yes", 0, "Freight", heads)
        self.assertEqual((line["due"], line["short"], line["result"][:8]), (0, None, "In order"))
        _, line = self.one("No", 0, "Freight", heads)
        self.assertEqual((line["due"], line["short"]), (4000, 4000))
        found, lines = check([[D(2025, 5, 5), "Fast Lorry Service", COMPANY, "Lorry freight", 200000, 0], [D(2025, 5, 6), "Tea Stall", "", "Tea", 10, 0], [D(2025, 5, 7), "Tea Stall", "", "Tea", 10, 0]])
        self.assertEqual((lines["Fast Lorry Service"]["due"], lines["Fast Lorry Service"]["short"]), (None, None))     # not known, so not written as nil
        self.assertIn("To confirm, 0.00 to 4,000.00 due", lines["Fast Lorry Service"]["result"])
        self.assertIn("declaration", found.findings[0])


class ReadingTheFile(unittest.TestCase):
    def test_the_stated_section_decides_and_a_wrong_one_is_named(self):
        heads = ["Date", "Name of deductee", "PAN", "Section", "Nature", "Amount paid/credited", "Rate of TDS (%)", "TDS deducted"]
        found, lines = check([[D(2025, 5, 5), "Mehta", COMPANY, "194C", "Audit fees", 80000, 2, 1600], [D(2025, 5, 6), "Rao", PERSON, "194J", "Fees", 80000, 2, 1600], [D(2025, 5, 7), "Shah", "ABCPS9999K", "194 J (b)", "Fees", 80000, 10, 8000],
                              [D(2025, 5, 8), "Bank of Pune", COMPANY, "194A", "Interest", 90000, 10, 9000], [D(2025, 5, 9), "Joshi", PERSON, "194IB", "Rent of flat", 90000, 2, 1800]], heads=heads)
        self.assertEqual({k: v["section"] for k, v in lines.items()}, {"Mehta": "194C", "Rao": "194J", "Shah": "194J(b)", "Bank of Pune": "194A"})
        self.assertRegex(lines["Bank of Pune"]["result"], "^No tax due, deducted all the same; no tax is deducted on interest paid to a bank")
        self.assertIn("section 194IB 90,000.00", found.basis)
        self.assertTrue(any(re.match(r"Section to check, Mehta: section 194C is used, while “Audit fees” points to 194J\(b\) \(10%\); TDS would then be 8,000.00 against 1,600.00", f) for f in found.findings), found.findings)
        self.assertTrue(any(f.startswith("To confirm, Rao (194J") and "10% for professional services or 2% for technical services" in f for f in found.findings), found.findings)

    def test_tax_is_worked_out_without_the_gst(self):
        heads = ["Bill date", "Vendor", "PAN", "Description", "Taxable value", "CGST", "SGST", "Invoice total", "TDS"]
        _, lines = check([[D(2025, 5, 5), "Mehta", COMPANY, "Consultancy", 80000, 7200, 7200, 94400, 8000], [D(2025, 5, 6), "Tea", "", "Tea", 100, 0, 0, 100, 0], [D(2025, 5, 7), "Tea", "", "Tea", 100, 0, 0, 100, 0]], heads=heads)
        self.assertEqual((lines["Mehta"]["paid"], lines["Mehta"]["short"]), (80000, None))
        heads = ["Bill date", "Vendor", "PAN", "Description", "CGST", "SGST", "Invoice total", "TDS"]
        _, lines = check([[D(2025, 5, 5), "Mehta", COMPANY, "Consultancy", 7200, 7200, 94400, 8000], [D(2025, 5, 6), "Tea", "", "Tea", 0, 0, 100, 0], [D(2025, 5, 7), "Tea", "", "Tea", 0, 0, 100, 0]], heads=heads)
        self.assertEqual((lines["Mehta"]["paid"], lines["Mehta"]["short"]), (80000, None))

    def test_a_project_or_a_place_is_not_what_was_bought(self):
        heads = ["Project", "Cost head", "Vendor", "Paid on", "Amount", "TDS"]
        _, lines = check([["Mall construction", "Cement", "Shree Depot Ltd", D(2025, 5, 5), 457000, 0], ["Mall construction", "Labour", "Yash & Co LLP", D(2025, 5, 6), 200000, 4000], ["Rent Plaza", "Cement", "Shree Depot Ltd", D(2025, 5, 7), 9000, 0]], heads=heads)
        self.assertEqual(list(lines), ["Yash & Co LLP"])

    def test_a_sheet_for_every_month_is_one_year(self):
        def month(m, *rows):
            return [[f"Expenses {m:%B %Y}"], HEADS, *([D(m.year, m.month, 5), *r] for r in rows), [D(m.year, m.month, 6), "Tea Stall", "", "Tea", 10, 0], [D(m.year, m.month, 7), "Tea Stall", "", "Tea", 10, 0]]
        sheets = {f"{m:%b}": month(m, ["Rao Legal", PERSON, "Legal fees", 30000, 0]) for m in (D(2025, 4, 1), D(2025, 5, 1), D(2025, 6, 1))}
        found, lines = check([], **sheets)
        self.assertEqual((lines["Rao Legal"]["paid"], lines["Rao Legal"]["due"], lines["Rao Legal"]["count"]), (90000, 9000, 3))
        self.assertEqual(len(found.table), 3)

    def test_a_ledger_with_its_vouchers(self):
        rows = []

        def voucher(day, number, narration, *legs):
            rows.extend([day, number, account, narration, debit, credit] for account, debit, credit in legs)
        voucher(D(2025, 4, 5), "J1", "Bill 12", ("Professional fees", 100000, None), ("CGST input", 9000, None), ("SGST input", 9000, None), ("TDS payable", None, 10000), ("Rao & Co", None, 108000))
        voucher(D(2025, 4, 9), "P1", "Paid against bill 12", ("Rao & Co", 108000, None), ("HDFC Bank", None, 108000))
        voucher(D(2025, 5, 5), "J2", "Bill 14", ("Repairs and maintenance", 80000, None), ("Fixit Services Ltd", None, 80000))
        voucher(D(2025, 5, 9), "P2", "Paid against bill 14", ("Fixit Services Ltd", 80000, None), ("HDFC Bank", None, 80000))
        voucher(D(2025, 6, 1), "P3", "Paid to Om Properties for June", ("Office rent", 60000, None), ("TDS payable", None, 3000), ("HDFC Bank", None, 57000))
        voucher(D(2025, 6, 4), "J3", "Bill 88", ("Legal charges", 70000, None), ("Shah Advocates", None, 70000))
        voucher(D(2025, 6, 30), "J4", "TDS on bill 88", ("Shah Advocates", 7000, None), ("TDS payable", None, 7000))
        ledger = {"Ledger": [["Asha Traders Pvt Ltd"], ["General ledger 2025-26"], ["Date", "Voucher No", "Account", "Narration", "Debit", "Credit"], *rows]}
        found, lines = check([], **ledger)
        self.assertEqual({k: (v["paid"], v["due"], v["held"], v["short"]) for k, v in lines.items()},
                         {"Rao & Co": (100000, 10000, 10000, None), "Fixit Services Ltd": (80000, 1600, 0, 1600), "Om Properties": (60000, 6000, 3000, 3000), "Shah Advocates": (70000, 7000, 7000, None)})
        without = {"Ledger": [*ledger["Ledger"][:3], *([*r[:2], "Rao & Co" if r[2] == "TDS payable" else r[2], *r[3:]] for r in rows)]}
        found, _ = check([], **without)
        self.assertIn("no account for the TDS deducted", found.unable["tds"])
        self.assertNotIsInstance(found.unable["tds"], Absent)

    def test_years_the_rates_are_not_held_for_are_named(self):
        found, _ = check([[D(2023, 5, 5), "Mehta", COMPANY, "Consultancy", 80000, 0], [D(2025, 5, 5), "Mehta", COMPANY, "Consultancy", 80000, 8000], [D(2025, 5, 6), "Tea", "", "Tea", 10, 0]])
        nothing, _ = check([["Mehta", COMPANY, "Consultancy", 80000, 8000]] * 3, title="Expenses", heads=HEADS[1:])
        self.assertEqual((nothing.rows, nothing.covers), ([], ()))
        self.assertIn("3 payments without a date, and the file does not say which year they are of", nothing.unable["tds"])
        self.assertIn("1 payment of 2023-24: the rates are held for 2024-25, 2025-26, 2026-27 only", found.unable["tds"])
        self.assertEqual(found.findings, [])

    def test_months_named_in_a_title_give_the_year(self):
        for title, end in (("Rent paid during April 2025 to March 2026", D(2026, 3, 31)), ("Apr-25 to Mar-26", D(2026, 3, 31)), ("from April to June 2025", D(2025, 6, 30)), ("Bills of May 12 to June 13", None), ("Marketing 2025 to 2026", None)):
            self.assertEqual(period_end_in([title]), end, title)

    def test_other_files_are_left_alone(self):
        for title, heads, row in (("Salary register March 2026", ["Emp Code", "Name", "Gross Salary", "TDS", "Net Pay"], ["E1", "Asha Rao", 90000, 9000, 81000]),
                                  ("Sales register", ["Date", "Customer", "Invoice", "Amount", "TDS"], [D(2025, 5, 5), "Rao", "S1", 90000, 9000]),
                                  ("Fixed deposits", ["Bank", "FD No", "Deposited On", "Principal", "Interest Booked", "TDS on Interest"], ["Bank of Pune", "F1", D(2025, 5, 5), 900000, 60000, 6000]),
                                  ("Bank statement", ["Date", "Narration", "Withdrawal", "Deposit", "Balance"], [D(2025, 5, 5), "Rent paid", 90000, None, 10000]),
                                  ("Prepaid expenses as at 31 March 2026", ["Date", "Party", "Particulars", "Amount", "Unexpired"], [D(2025, 5, 5), "Om Properties", "Office rent", 90000, 10000]),
                                  ("Creditors ageing", ["Vendor", "Bill date", "Days overdue", "Amount"], ["Rao Legal", D(2025, 5, 5), 40, 90000])):
            found, _ = check([], name="file.xlsx", Sheet1=[["Asha Traders Pvt Ltd"], [title], heads, row, row, row])
            self.assertIsNone(found, title)


class TheLaw(unittest.TestCase):
    def test_every_figure_of_the_law_is_in_the_data_file_with_its_source(self):
        held = json.loads(tds.RATES.read_text(encoding="utf-8"))
        kinds = {h["key"] for h in held["heads"]}
        self.assertEqual({h["section"][:4] for h in held["heads"]}, {"192", "194A", "194C", "194H", "194I", "194J", "194Q"})
        for period in held["periods"]:
            self.assertEqual(set(period["heads"]), kinds, period["year"])
        code = re.sub(r'""".*?"""|#.*', "", Path(tds.__file__).read_text(encoding="utf-8"), flags=re.S)
        for figure in ("30000", "50000", "100000", "240000", "5000000", "15000", "20000", "194A", "194C", "194H", "194I", "194J", "0.1,", "206AA", "40(a)", "201(1A)", "3CD", "3(vii)"):
            self.assertNotIn(figure, code, "a rate, limit or section of the law is written in the code")


class InAFullReview(unittest.TestCase):
    PROMPT = "analyse all this client data fully and prepare the audit workpapers"

    def review(self, **files):
        folder = Path(tempfile.mkdtemp())
        try:
            for name, rows in files.items():
                (folder / f"{name}.xlsx").write_bytes(book(**{name.capitalize(): rows}))
            found = full_review.perform(task_router.full_review(self.PROMPT), [(p, p.name) for p in sorted(folder.iterdir())])
            found.book = load_workbook(io.BytesIO(found.path.read_bytes()))
            shutil.rmtree(found.path.parent)
            return found
        finally:
            shutil.rmtree(folder)

    def said(self, found, sheet):
        return "\n".join(" ".join(str(c) for c in row if c is not None) for row in found.book[sheet].iter_rows(values_only=True))

    ROWS = [[D(2025, 5, 5), "Mehta Consultants", COMPANY, "Consultancy charges", 80000, 1600], [D(2025, 6, 5), "Small Legal", PERSON, "Legal fees", 20000, 0], [D(2025, 7, 5), "Nita Shah", PERSON, "Commission", 30000, 0],
            [D(2025, 8, 5), "City Power", "", "Electricity", 7000, 0]]

    def test_a_sheet_of_its_own(self):
        found = self.review(expenses=[["Asha Traders Pvt Ltd"], ["Expenses for the year ended 31 March 2026"], HEADS, *self.ROWS])
        sheet = self.said(found, "TDS")
        for words in ("Mehta Consultants", "Short: 6,400.00", "Nita Shah", "Missing", "Below the limit", "Electricity 7,000.00", "Finance Act 2025 (No. 7 of 2025)", "https://www.incometaxindia.gov.in/w/section-194j-29", "Limitation: The official pages"):
            self.assertIn(words, sheet)
        self.assertNotIn("blog", sheet)
        self.assertIn("TDS", self.said(found, "Index"))
        self.assertIn("Mehta Consultants", full_review.reply(found))
        self.assertFalse([g for g in found.gaps if g.what == "TDS"])

    def test_without_a_tds_column_it_is_on_the_list_of_what_was_not_done(self):
        found = self.review(expenses=[["Asha Traders Pvt Ltd"], ["Expenses for the year ended 31 March 2026"], HEADS[:-1], *(r[:-1] for r in self.ROWS)])
        self.assertNotIn("TDS", found.book.sheetnames)
        gap = next(g for g in found.gaps if g.what == "TDS")
        self.assertTrue(gap.applies)                    # tax is due by the limits, so the review is not finished without it
        self.assertIn("no column for the TDS deducted", gap.why)
        self.assertIn("2 parties: Mehta Consultants (194J(b), 10% of 80,000.00: 8,000.00)", gap.why)
        self.assertIn("no column for the TDS deducted", self.said(found, "Not done and why"))

    def test_below_every_limit_a_missing_column_leaves_nothing_open(self):
        found = self.review(expenses=[["Asha Traders Pvt Ltd"], ["Expenses for the year ended 31 March 2026"], HEADS[:-1], *([*r[:4], 900] for r in self.ROWS)])
        gap = next(g for g in found.gaps if g.what == "TDS")
        self.assertFalse(gap.applies)
        self.assertIn("TDS", self.said(found, "Not done and why"))


if __name__ == "__main__":
    unittest.main()
