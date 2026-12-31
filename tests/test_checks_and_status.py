"""A reply says Completed only for work that was done, and the checks behind it are right on files of other shapes.

Every file here is made up. The expected figures were worked out by hand, not taken from the program."""

import datetime as dt
import io
import json
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))
import test_phase_a as base  # noqa: E402
from openpyxl import Workbook  # noqa: E402

from audit_agent.agent import completion  # noqa: E402
from audit_agent.agent.ollama_client import OllamaClient  # noqa: E402
from audit_agent.platform import archives  # noqa: E402
from audit_agent.tools import bank_books, document_intelligence, loan_review  # noqa: E402
from audit_agent.workpapers import asked, documents, readers  # noqa: E402

D = dt.date


def book(**sheets):
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(name)
        for row in rows:
            ws.append(row)
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def page(*texts):
    return {"sections": [{"title": f"Page {i}", "kind": "page", "text": t, "source_location": {"kind": "page", "page": i}} for i, t in enumerate(texts, 1)], "tables": []}


TB_AGREES = [["Meghna Traders"], ["Trial Balance as on 31.03.2025"], [], ["Particulars", "Dr. (Rs.)", "Cr. (Rs.)"], ["Capital Account", None, 900000], ["Drawings", 50000, None],
             ["Sundry Creditors", None, 210000], ["Sundry Debtors", 340000, None], ["Plant and Machinery", 500000, None], ["Accumulated depreciation", None, 90000],
             ["Sales", None, 1450000], ["Purchases", 1100000, None], ["Salaries", 234000, None], ["Closing Stock", 426000, None], ["Total", 2650000, 2650000]]
TB_WRONG = [["Name of ledger", "Under", "Debit", "Credit"], ["Equity Share Capital", "Equity", None, 500000], ["Trade payables", "Current liabilities", None, 150000],
            ["Freight outward", "Indirect expenses", None, 20000], ["Machinery", "Fixed Assets", 400000, None], ["Trade receivables", "Current assets", 250000, None],
            ["Revenue", "Income", None, 300000], ["Raw material consumed", "Direct expenses", 220000, None], ["Cash at bank", "Current assets", 100000, None]]
ASSETS = [["Kadam Foods"], ["Fixed Assets Register FY 2024-25"], ["Item", "Category", "Date of capitalisation", "Original cost", "Salvage value", "Depreciation FY 2024-25"],
          ["Delivery van", "Vehicles", D(2022, 4, 1), 800000, 40000, 95000], ["Laptop - accounts", "Computers", D(2023, 4, 1), 60000, 3000, 19000],
          ["Mixer grinder line", "Plant & Machinery", D(2020, 4, 1), 1500000, 75000, 150000], ["Laptop - sales", "Computers", D(2020, 4, 1), 50000, 2500, 15833],
          ["Freehold land", "Land", D(2015, 6, 1), 2500000, 0, 0], ["Generator", "Plant & Machinery", D(2025, 1, 1), 300000, 15000, 19000]]
WAGES = [["Ganga Retail LLP"], ["Wage sheet - June 2025"], ["Emp ID", "Name", "Basic+DA", "HRA", "Total Earnings", "EPF (Employee)", "EPF Employer", "ESIC", "Prof Tax", "Total Deductions", "Net Payable"],
         ["E01", "Asha", 12000, 4000, 16000, 1440, 1440, 120, 200, 1760, 14240], ["E02", "Bimal", 15000, 7000, 22000, 1800, 1800, 0, 200, 2000, 20000],
         ["E03", "Chandu", 10000, 3000, 13000, 1200, 1200, 90, 200, 1490, 11510], ["E04", "Deepa", 14000, 5000, 19000, 1500, 1500, 143, 200, 1843, 17157],
         ["E05", "Ekta", 25000, 9000, 34000, 1800, 1800, 0, 200, 2000, 32500]]
CASH = [["Cash book from 01/04/2025 to 30/04/2025"], ["Date", "Vch No", "Particulars", "Receipts", "Payments", "Balance"], [D(2025, 4, 1), "", "Opening balance", None, None, 60000],
        [D(2025, 4, 3), "C2", "Cash withdrawn from bank", 50000, None, 110000], [D(2025, 4, 4), "C3", "Paid to Suresh for repairs", None, 10000, 100000],
        [D(2025, 4, 5), "C4", "Paid to Anil Stores for stationery, bill 77", None, 6000, 94000], [D(2025, 4, 5), "C5", "Paid to Anil Stores for tea", None, 5500, 88500],
        [D(2025, 4, 9), "C6", "Paid to Anil Stores for stationery, bill 77", None, 6000, 82500], [D(2025, 4, 10), "C7", "Deposited into bank", None, 30000, 52500],
        [D(2025, 4, 11), "C8", "Paid to Verma Tyres", None, 10001, 42499]]
PURCHASES = [["Purchase register 2025-26"], ["Bill date", "Party", "GSTIN", "Bill no", "Taxable amt", "GST %", "CGST", "SGST", "IGST", "Bill value"],
             [D(2025, 5, 1), "Alpha", "27AAACA1111A1Z5", "A1", 10000, 18, 900, 900, 0, 11800], [D(2025, 5, 2), "Beta", "29AAACB1111B1Z5", "B7", 20000, 12, 0, 0, 2400, 22400],
             [D(2025, 5, 3), "Alpha", "27AAACA1111A1Z5", "A2", 5000, 5, 250, 250, 0, 5500], [D(2025, 5, 4), "Gama", "27AAACG1111G1Z5", "G3", 8000, 18, 900, 900, 0, 9800]]
INVOICE = """ORIGINAL FOR RECIPIENT
TAX INVOICE
Shree Balaji Enterprises
Shop 4, Nehru Market, Pune 411001
Invoice No: SBE-88 Dated: 3 Jan 2026
Buyer: Kaveri Foods LLP
Sr Item HSN Qty Rate Amount
1 Steel rack 9403 3 4,500.00 13,500.00
2 Plastic crate 25 kg 3923 10 350.00 3,600.00
Sub Total 17,100.00
Less: Trade discount 100.00
Freight charges 500.00
IGST 18% 3,150.00
Grand Total Rs. 20,650.00
Rupees Twenty Thousand Six Hundred Fifty Only"""
BALANCE_SHEET = """Lumbini Hotels Limited
Balance Sheet as at 31st March, 2025
Particulars Note No. As at 31st March, 2025 As at 31st March, 2024
ASSETS
Non-current assets
Property, plant and equipment 3 410.25 398.10
Other financial assets 4(a) 12.00 -
Total non-current assets 422.25 398.10
Current assets
Inventories 5 18.40 17.95
Trade receivables 6 44.10 39.00
Cash and cash equivalents 7 22.25 30.05
Total current assets 84.75 87.00
Total assets 507.00 485.10"""
LIABILITIES = """Lumbini Hotels Limited
Balance Sheet as at 31st March, 2025 (continued)
Particulars Note No. As at 31st March, 2025 As at 31st March, 2024
EQUITY AND LIABILITIES
Equity
Equity share capital 8 100.00 100.00
Other equity 9 210.00 190.10
Total equity 310.00 290.10
Current liabilities
Borrowings 10 120.00 125.00
Trade payables 11 70.00 70.00
Total current liabilities 197.00 195.00
Total equity and liabilities 507.00 485.10"""
AGREEMENT = """FACILITY AGREEMENT
This Agreement is entered into by and between Sagarmatha Finance Company Ltd. (hereinafter called "the Lender") and Karnali Agro Industries Pvt. Ltd. (the "Borrower").
1. Loan
1.1 The Lender sanctions a term loan facility of NPR 25,000,000 to the Borrower for a cold store.
2. Pricing
2.1 The Loan carries interest at 11.50% per annum on the outstanding balance.
2.2 Penal interest of 3% per annum shall be charged on overdue amounts.
3. Repayment
3.1 The Loan shall be repaid in 20 quarterly instalments after a moratorium of 12 months.
4. Undertakings
4.1 The Borrower shall maintain a debt to equity ratio not exceeding 3.00:1. The current ratio shall be at least 1.20 at every year end.
5. Default
5.1 Non-payment of any sum within 15 days of its due date shall be an event of default.
5.2 Upon default the Lender may accelerate the Loan and enforce the security."""


def agreement(*rows):
    paper = page(AGREEMENT)
    paper["tables"] = [{"headers": ["Item", "Details"], "rows": [{"cells": [{"raw_value": v} for v in row]} for row in rows],
                        "source_location": {"section": "Annexure A"}}]
    return paper


class CompletedMeansDone(unittest.TestCase):
    def settle(self, request, **known):
        work = completion.Work(request=request)
        work.did(known.get("did", ()))
        work.could_not(known.get("unable", {}))
        work.unvouched, work.free_text = known.get("unvouched", ""), known.get("free", False)
        return completion.settle({"status": known.get("status", "COMPLETED"), "content": "Here it is."}, work)

    def test_a_piece_nobody_did_is_named(self):
        done = self.settle("Check the PF, ESI and net pay", did=("pf", "net_pay"))
        self.assertEqual(done["status"], "PARTIAL")
        self.assertIn("Still missing", done["content"])
        self.assertIn("ESI", done["content"])
        self.assertNotIn("PF)", done["content"].split("Here it is.")[0])
        self.assertEqual(self.settle("Check the PF, ESI and net pay", did=("pf", "esi", "net_pay"))["status"], "COMPLETED")

    def test_the_reason_is_given_when_it_could_not_be_done(self):
        self.assertIn("no ESI column", self.settle("check ESI", unable={"esi": "the register has no ESI column"})["content"])

    def test_an_engine_that_says_nothing_vouches_for_nothing(self):
        for request in ("does the tb tally?", "bank reco karo", "any bill paid twice?", "depn check as per schedule II", "is the current ratio ok? compute it"):
            self.assertEqual(self.settle(request)["status"], "PARTIAL", request)

    def test_a_free_answer_about_the_files_is_not_a_check(self):
        self.assertEqual(self.settle("What does this file say about leases?", unvouched="not checked", free=True)["status"], "PARTIAL")
        self.assertEqual(self.settle("list the suppliers above 5 lakh", unvouched="not checked", free=True)["status"], "PARTIAL")

    def test_greetings_and_general_questions_stay_completed(self):
        for request in ("hello", "thanks a lot", "What is section 40A(3)?", "how do I check depreciation?"):
            self.assertEqual(self.settle(request, unvouched="not checked", free=True)["status"], "COMPLETED", request)

    def test_with_files_attached_an_engine_has_to_stand_behind_the_reply(self):
        """A route that forgets to say what it did ends as Partial, never as Completed."""
        reply = {"status": "COMPLETED", "content": "The bank differs because of timing."}
        for request in ("Why does the bank balance differ from our books?", "summarise this sheet", "what does this file say about rent?"):
            self.assertEqual(completion.settle(reply, completion.Work(request=request), files=True)["status"], "PARTIAL", request)
        self.assertEqual(completion.settle(reply, completion.Work(request="summarise this sheet", vouched="worked out from the rows"), files=True)["status"], "COMPLETED")
        self.assertEqual(completion.settle(reply, completion.Work(request="hello"), files=True)["status"], "COMPLETED")

    def test_a_piece_needed_on_every_file_is_not_done_by_one_of_them(self):
        work = completion.Work(request="is the total on each invoice right?")
        work.did(asked.keys(work.request))
        work.could_not({"invoice_arithmetic": "the total could not be read in b.png"}, everywhere=True)
        self.assertIn("b.png", completion.settle({"status": "COMPLETED", "content": "x"}, work)["content"])


class WhatIsAsked(unittest.TestCase):
    def test_other_wordings_mean_the_same(self):
        for request, wanted in (("tb tally hai kya", "tally"), ("Does the trial balance balance?", "tally"), ("reconcile the cash book with the bank", "bank_reconciliation"),
                                ("bills paid double?", "paid_twice"), ("any cash payment more than 10000 u/s 40A(3)?", "cash_limit"), ("PF sahi kata hai kya check karo", "pf"),
                                ("how much ITC can be claimed", "credit_available"), ("isme kya kya hai", "contents"), ("What files are in this zip?", "contents"),
                                ("is bill ka supplier kaun hai", "supplier"), ("quick ratio nikalo", "ratio:quick ratio")):
            self.assertIn(wanted, asked.keys(request), request)

    def test_what_is_declined_is_not_asked(self):
        self.assertNotIn("bank_reconciliation", asked.keys("Look at the bank statement, do not do a reconciliation"))

    def test_work_outside_the_known_pieces_is_noticed(self):
        self.assertTrue(asked.unrecognised("Check the PF and also check the gratuity on salaries"))
        request = "Check the PF and also check the TDS on salaries"            # TDS is a known piece since it has a check of its own: still missing while only PF was done
        self.assertEqual(asked.keys(request), ["pf", "tds"])
        work = completion.Work(request=request)
        work.did(["pf"], "PF")
        self.assertEqual(completion.missing(work), ["tax deducted at source (TDS)"])
        self.assertTrue(asked.unrecognised("Does it tally? Then compute the debtor days"))
        self.assertFalse(asked.unrecognised("Check the PF and ESI and list the employees where it is wrong", "employee salary register"))


    def test_no_part_of_a_message_is_passed_over(self):
        for request, left in (("Check PF. Who approved the overtime?", "Who approved the overtime"), ("does the tb tally, who prepared it, and when was it signed", "who prepared it"),
                              ("Check PF, ESI and gratuity in this salary register", "gratuity in this salary register"), ("Is everything right here? Check PF", "Is everything right here"),
                              ("Give me current ratio and the working capital days", "the working capital days"), ("reconcile the bank, how many cheques are older than 90 days", "how many cheques are older than 90 days")):
            self.assertIn(left, asked.unrecognised(request), request)

    def test_ordinary_wordings_leave_nothing_over(self):
        for request in ("Is my TB in balance? If not by how much, and point out anything odd in the balances", "Verify the casting of these financials and tell me the liquidity and profitability ratios",
                        "Extract the vendor name, invoice no, date and amount from this scan and see whether GST has been charged properly", "Why does the bank balance differ from our books?",
                        "What do we owe under this agreement if we default, and which ratios must we maintain?", "Does the balance sheet balance in both years? What is the debt equity ratio?",
                        "trial balance me debit credit barabar hai? kaunse account ka balance ulta side hai", "Please foot the balance sheet and profit & loss. Also work out the current ratio and NP margin, CY and PY.",
                        "What does this bill say - who issued it, bill no., dated when, how much in total? Recheck the tax calculation.", "What is the eligible ITC as per this 2B, and which bills can't we claim?",
                        "Recompute depreciation as per Companies Act 2013 and tell me the differences", "recompute the depreciation on plant and machinery, vehicles and computers", "check PF and ESI of march and april"):
            self.assertTrue(asked.keys(request), request)
            self.assertEqual(asked.unrecognised(request), [], request)


class ReadingTables(unittest.TestCase):
    def table(self, rows):
        return readers.read_sheet("Sheet", [list(r) + [None] * (max(map(len, rows)) - len(r)) for r in rows], "x.xlsx")

    def test_two_line_headings_and_page_totals(self):
        t = self.table([["Date", "Particulars", "Amount", ""], ["", "", "Debit", "Credit"], [D(2025, 4, 1), "Rent", 100, None], [D(2025, 4, 2), "Sales", None, 250], ["", "Page total", 100, 250],
                        [D(2025, 4, 3), "Fuel", 40, None], [D(2025, 4, 4), "Fees", None, 60], ["", "Total", 140, 310]])
        self.assertEqual(len(t.records), 4)
        debit = next(c for c in t.columns if "debit" in c.casefold())
        self.assertEqual(sum(readers.num(r[debit]) or 0 for r in t.records), 140)

    def test_codes_are_never_added_and_closing_stock_is_an_account(self):
        t = self.table([["Code", "Ledger", "Debit", "Credit"], [1001, "Closing Stock", 500, None], [1002, "Capital", None, 900], [1003, "Bank", 400, None]])
        self.assertEqual([r["Ledger"] for r in t.records], ["Closing Stock", "Capital", "Bank"])
        self.assertFalse(t.added_up("Code"))
        self.assertTrue(t.added_up("Debit"))

    def test_a_list_of_terms_in_word_keeps_every_row(self):
        rows = [["Loan amount", "Rs 10,00,000"], ["Rate of interest", "9% p.a."], ["Tenure", "5 years"], ["Processing fee", "1% of the loan"]]
        at, headers, header_rows, _ = document_intelligence._word_table_header(rows)
        self.assertEqual((at, headers, header_rows), (-1, ["Item", "Details"], []))
        at, headers, header_rows, _ = document_intelligence._word_table_header([["Item", "Term"], *rows])
        self.assertEqual((at, headers, header_rows), (0, ["Item", "Term"], [1]))


class BankAndBooks(unittest.TestCase):
    def test_the_bank_account_is_taken_out_of_a_ledger_of_all_accounts(self):
        ledger = [{"Date": "2025-04-01", "Account": a, "Debit": d, "Credit": c} for a, d, c in
                  (("Nabil Bank Current A/c", 100, None), ("Rent", None, 100), ("Nabil Bank Current A/c", None, 40), ("Fuel", 40, None))]
        rows, name, others = bank_books.bank_account_only(ledger, "Statement of account Nabil Bank")
        self.assertEqual((len(rows), others), (2, []))
        self.assertIn("Nabil", name)

    def test_the_shared_reference_is_the_cheque_number_not_the_voucher(self):
        left = [{"Voucher No": f"BP/{i}", "Cheque No": 5000 + i} for i in range(4)]
        self.assertEqual(bank_books.shared_reference(left, [{"Ref No": str(5000 + i)} for i in range(4)]), ("Cheque No", "Ref No"))


    def test_the_direction_of_an_amount_is_read_wherever_the_bank_puts_it(self):
        want = [(45000, None), (None, 80000)]
        for rows in ([{"Date": "2025-07-04", "Dr/Cr": "Dr", "Amount": 45000}, {"Date": "2025-07-05", "Dr/Cr": "Cr", "Amount": 80000}],
                     [{"Date": "2025-07-04", "Type": "DEBIT", "Amount": 45000}, {"Date": "2025-07-05", "Type": "CREDIT", "Amount": 80000}],
                     [{"Date": "2025-07-04", "Amount (NPR)": "45,000.00 Dr"}, {"Date": "2025-07-05", "Amount (NPR)": "80,000.00 Cr"}]):
            got = bank_books.by_marker(rows, "bank_statement")
            self.assertEqual([tuple(bank_books.parse_currency_or_number(r[c]) if r[c] else None for c in ("Withdrawal", "Deposit")) for r in got], want)
        signed = [{"Date": "2025-07-04", "Dr/Cr": "Dr", "Amount": -45000}]
        self.assertEqual(bank_books.by_marker(signed, "bank_statement"), signed)       # the sign says it already

    def test_a_file_says_which_side_it_is(self):
        for text, side in (("cashbook_himal.xlsx", "book"), ("Bank Book - Nabil Bank", "book"), ("Statement for July 2025", "bank_statement"), ("HDFC-passbook.csv", "bank_statement"), ("july.xlsx", None)):
            self.assertEqual(bank_books.side_named(text), side, text)


class Invoices(unittest.TestCase):
    ALL = ["supplier", "document_number", "document_date", "document_total", "invoice_arithmetic"]

    def test_every_part_and_the_wrong_line(self):
        p, = documents.invoice_checks("a.pdf", page(INVOICE), self.ALL)
        self.assertEqual((set(p.covers), p.unable), (set(self.ALL), {}))
        for part in ("Shree Balaji Enterprises", "SBE-88", "03-01-2026", "20,650.00"):
            self.assertIn(part, p.answer)
        self.assertEqual(len(p.findings), 1)                                      # 10 x 350 is 3,500; everything else agrees
        self.assertIn("3,500.00: 100.00 too much", p.findings[0])

    def test_a_total_that_cannot_be_read_is_not_a_correct_one(self):
        p, = documents.invoice_checks("a.pdf", page(INVOICE.replace("Grand Total Rs. 20,650.00\n", "")), self.ALL)
        self.assertNotIn("invoice_arithmetic", p.covers)
        self.assertIn("total", p.unable["invoice_arithmetic"])

    def test_words_against_figures(self):
        self.assertEqual(documents.amount_in_words("Rupees One Lakh Two Thousand Eight Hundred Fifty Two Only"), 102852)
        p, = documents.invoice_checks("a.pdf", page(INVOICE.replace("Fifty Only", "Five Only")), self.ALL)
        self.assertTrue(any("in words" in f for f in p.findings))

    def test_a_colon_the_reader_of_scans_took_for_something_else(self):
        def read(*lines, scanned=True):
            document = page("\n".join(["TAX INVOICE", "Shree Balaji Enterprises", *lines, "Total 100.00"]))
            document["sections"].append({"text": lines[0], "source_location": {"kind": "ocr_line" if scanned else "page", "page": 1}})
            got = documents.read_invoice(document)
            return got.get("number"), f"{got['date']:%d-%m-%Y}" if got.get("date") else None
        for odd in ("1", "I", "l", "|", "!", ";"):
            self.assertEqual(read(f"Invoice No. {odd} SBE/25-26/0417", f"Coimbatore 641021 Date {odd} 14-02-2026"), ("SBE/25-26/0417", "14-02-2026"), odd)
        self.assertEqual(read("Invoice No : 1", "Date : 14-02-2026"), ("1", "14-02-2026"))
        self.assertEqual(read("Invoice No 1 Date 14-02-2026", "Due Date 1 16-03-2026"), ("1", "14-02-2026"))      # 1 is the number here
        self.assertEqual(read("Invoice No. 7", "Date 1 4-02-2026"), ("7", None), "a day torn apart is not guessed")
        self.assertEqual(read("Invoice No. 1 SBE/25", "Date 1 14-02-2026", scanned=False), ("1", None), "text that was typed stands as it is")

    def test_an_agreement_is_not_an_invoice(self):
        self.assertFalse(documents.is_invoice(page(AGREEMENT)))


class Statements(unittest.TestCase):
    def check(self, *wanted):
        import tempfile
        data = readers.Inputs(tempfile.mkdtemp())
        doubtful = documents.add(data, "fs.pdf", page(BALANCE_SHEET, LIABILITIES))
        return documents.statement_checks(data, list(wanted), doubtful)

    def test_totals_over_two_pages(self):
        p, = self.check("totals")
        text = " ".join(p.findings)                                               # 120 + 70 is 190, not 197; last year 125 + 70 is 195
        self.assertIn("Total current liabilities (As at 31st March, 2025) is shown as 197.00, but its 2 lines add up to 190.00", text)
        self.assertNotIn("2024)", text)
        self.assertEqual(p.covers, ("totals",))

    def test_ratios_for_both_years_and_one_that_is_impossible(self):
        p, = self.check("ratio:current ratio", "ratio:quick ratio", "ratio:net profit margin")
        self.assertIn("**0.43** (As at 31st March, 2025: 84.75 ÷ 197.00); **0.45**", p.answer)      # 87.00 / 195.00 = 0.446
        self.assertIn("**0.34**", p.answer)                                                         # (84.75 - 18.40) / 197.00
        self.assertIn("revenue", p.unable["ratio:net profit margin"])


class Agreements(unittest.TestCase):
    def test_the_same_matter_with_two_figures(self):
        result = loan_review.review(agreement(["Sanctioned loan", "NPR 25,000,000"], ["Interest rate", "11.50% p.a."], ["Repayment", "24 quarterly instalments"],
                                              ["Moratorium", "12 months"], ["Current ratio (minimum)", "1.33"], ["Penal interest", "2% p.a."]))
        self.assertEqual({(c["about"], c["one"], c["other"]) for c in result["conflicts"]},
                         {("Repayment", "20 instalments", "24 instalments"), ("Current ratio (minimum)", "1.20", "1.33"), ("Penal interest", "3%", "2%")})
        self.assertEqual(len(result["covenants"]), 2)
        self.assertTrue(result["default"]["events"] and result["default"]["consequences"])

    def test_no_conflict_is_raised_where_everything_agrees(self):
        self.assertEqual(loan_review.review(agreement(["Interest rate", "11.50% p.a."], ["Repayment", "20 quarterly instalments"], ["Penal interest", "3% p.a."]))["conflicts"], [])

    def test_only_what_was_asked_is_shown_and_what_is_absent_is_said(self):
        result = loan_review.review(page('1. The Lender grants a loan of Rs 50,00,000 to the Borrower.\n2. Interest shall be 10% per annum.'))
        self.assertNotIn("Key terms", loan_review.chat_summary("a.docx", result, ["covenants"]))
        self.assertEqual(set(loan_review.performed(result)[1]), {"covenants", "on_default"})


class Archives(unittest.TestCase):
    ALLOWED = {".csv", ".xlsx"}

    def zipped(self, *members):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
            for name, content in members:
                z.writestr(name, content)
        return out.getvalue()

    def test_names_never_lead_out_and_nothing_is_dropped_in_silence(self):
        got = archives.unpack(self.zipped(("../../etc/evil.csv", "a,b\n1,2"), ("April/ledger.csv", "a"), ("May/ledger.csv", "b"), ("x\\y\\win.csv", "c"), ("notes.md", "x"),
                                          ("inner.zip", "x"), ("empty.csv", ""), ("__MACOSX/._a.csv", "x"), (".DS_Store", "x")), self.ALLOWED)
        self.assertEqual([n for n, _, _ in got.files], ["evil.csv", "ledger.csv", "May_ledger.csv", "win.csv"])
        self.assertEqual({n for n, _ in got.left_out}, {"notes.md", "inner.zip", "empty.csv"})

    def test_limits(self):
        with self.assertRaises(ValueError):
            archives.unpack(b"not a zip", self.ALLOWED)
        with self.assertRaises(ValueError):
            archives.unpack(self.zipped(*((f"{i}.csv", "a") for i in range(archives.MAX_MEMBERS + 1))), self.ALLOWED)
        with mock.patch.object(archives, "MAX_MEMBER_BYTES", 1000):                # a small zip that unpacks into something large
            got = archives.unpack(self.zipped(("bomb.csv", "0" * 100000), ("fine.csv", "a")), self.ALLOWED)
        self.assertEqual(([n for n, _, _ in got.files], [n for n, _ in got.left_out]), (["fine.csv"], ["bomb.csv"]))
        with mock.patch.object(archives, "MAX_TOTAL_BYTES", 1000), self.assertRaises(ValueError):
            archives.unpack(self.zipped(("a.csv", "0" * 900), ("b.csv", "0" * 900)), self.ALLOWED)


def no_model(*args, **kwargs):
    raise AssertionError("These checks must not need the model.")


class InTheChat(base.PhaseAServer):
    """The whole way: upload, question, reply and its status, with the model switched off."""

    def ask(self, name, data, prompt):
        ids = [self.upload(n, d) for n, d in ([(name, data)] if data is not None else name)]
        with mock.patch.object(OllamaClient, "chat", autospec=True, side_effect=no_model):
            status, _, body = self.raw("POST", f"/api/engagements/{self.engagement}/assistant/turn", {"prompt": prompt, "evidence_ids": ids})
        self.assertEqual(status, 200)
        return [json.loads(b.split("\n")[1][6:]) for b in body.decode().split("\n\n") if b.startswith("event: ")][-1]

    def test_trial_balances(self):
        final = self.ask("tb_ok.xlsx", book(TB=TB_AGREES), "tb tally hai kya")
        self.assertEqual(final["status"], "COMPLETED")
        self.assertIn("agree: 2,650,000.00", final["content"])
        final = self.ask("tb_bad.xlsx", book(Sheet1=TB_WRONG), "Check if the trial balance agrees and list accounts with abnormal balances")
        self.assertEqual(final["status"], "COMPLETED")                              # 970,000 of debits against 970,000 of credits, freight on the wrong side
        self.assertIn("Freight outward", final["content"])

    def test_depreciation(self):
        text = self.ask("far.xlsx", book(FA=ASSETS), "verify the depn charged for the year as per schedule II, SLM")["content"]
        self.assertIn("Mixer grinder line: depreciation shown 150,000.00, should be 95,000.00", text)    # 1,425,000 / 15
        self.assertIn("Laptop - sales: depreciation shown 15,833.00, should be 0.00", text)              # three years ended on 31-03-2023
        self.assertRegex(text, r"Generator: depreciation shown 19,000\.00, should be 4,68[45]\.")        # 285,000 / 15 x 90/365
        self.assertNotIn("Delivery van", text)

    def test_depreciation_at_the_registers_own_rate(self):
        rows = [["Trishuli Press"], ["Fixed asset schedule 2024-25 (WDV)"], ["Asset", "Purchase date", "Cost", "WDV 01.04.2024", "Rate %", "Depreciation 2024-25"],
                ["Printing machine", D(2022, 4, 1), 1000000, 670810, 18.10, 121417], ["Delivery van", D(2023, 4, 1), 700000, 481390, 31.23, 120000], ["Weighbridge", D(2024, 4, 1), 50000, 50000, 25.89, 12945]]
        final = self.ask("wdv.xlsx", book(FA=rows), "check the depreciation, WDV method")
        self.assertEqual(final["status"], "COMPLETED")
        self.assertIn("Delivery van: depreciation shown 120,000.00, should be 150,338.00", final["content"])    # 31.23% of 481,390
        self.assertIn("class is not in Schedule II: Weighbridge", final["content"])
        self.assertNotIn("Printing machine", final["content"])

    def test_bank_book_and_statement_that_do_not_say_so_in_their_names(self):
        books = [["Himal Tea Traders"], ["Bank Book - Nabil Bank"], ["Dt", "Chq/Ref", "Details", "Receipts", "Payments", "Closing"], [D(2025, 7, 1), "", "Opening Balance", None, None, 200000],
                 [D(2025, 7, 2), "100201", "Paid Sunrise Packers", None, 45000, 155000], [D(2025, 7, 5), "N7781", "Received from Lotus Hotel", 80000, None, 235000], [D(2025, 7, 31), "100204", "Paid Kosi Transport", None, 22000, 213000]]
        bank = [["NABIL BANK"], ["Statement for July 2025"], ["Transaction Date", "Narration", "Instrument No", "Dr/Cr", "Amount", "Balance"], [D(2025, 7, 1), "Opening Balance", "", "", None, 200000],
                [D(2025, 7, 4), "CHQ PAID SUNRISE", "100201", "Dr", 45000, 155000], [D(2025, 7, 5), "IPS LOTUS HOTEL", "N7781", "Cr", 80000, 235000], [D(2025, 7, 31), "SMS CHARGES", "", "Dr", 250, 234750]]
        final = self.ask([("himal.xlsx", book(A=books)), ("nabil.xlsx", book(B=bank))], None, "Prepare BRS")
        self.assertEqual(final["status"], "COMPLETED")
        for part in ("Paid Kosi Transport, ref 100204: 22,000.00", "SMS CHARGES: 250.00", "explain all of it"):
            self.assertIn(part, final["content"])

    def test_a_plan_vouches_for_its_steps_and_for_nothing_else(self):
        books = [["Date", "Voucher No", "Particulars", "Debit", "Credit"], [D(2025, 7, 2), "100201", "Sunrise Packers", None, 45000], [D(2025, 7, 5), "N7781", "Lotus Hotel", 80000, None]]
        bank = [["Date", "Ref", "Description", "Withdrawal", "Deposit"], [D(2025, 7, 2), "100201", "Sunrise", 45000, None], [D(2025, 7, 5), "N7781", "Lotus", None, 80000]]
        files = [("bank_book.xlsx", book(A=books)), ("bank_statement.xlsx", book(B=bank))]
        self.assertEqual(self.ask(files, None, "Reconcile the bank book with the bank statement and explain the differences")["status"], "COMPLETED")
        final = self.ask(files, None, "Reconcile the bank book with the bank statement, explain the differences and check the gratuity provision")
        self.assertNotEqual(final.get("status"), "COMPLETED")
        self.assertIn("gratuity provision", final["content"].split("\n\n")[0])

    def test_a_question_added_to_a_check_is_not_swallowed(self):
        final = self.ask("wages.xlsx", book(June=WAGES), "Check PF. Who approved the overtime?")
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("Who approved the overtime", final["content"].split("\n\n")[0])

    def test_payroll_without_a_rules_sheet(self):
        final = self.ask("wages.xlsx", book(June=WAGES), "PF aur ESI sahi kata hai kya check karo, net salary bhi")
        self.assertEqual(final["status"], "COMPLETED")
        for wrong in ("Chandu: ESI shown 90.00, should be 98.00", "Deepa: PF shown 1,500.00, should be 1,680.00", "Ekta: net pay shown 32,500.00"):
            self.assertIn(wrong, final["content"])
        self.assertNotIn("Asha", final["content"])

    def test_cash_and_double_payments(self):
        final = self.ask("cash.xlsx", book(**{"Cash Book": CASH}), "any cash payment more than 10000 u/s 40A(3)? and any bill paid twice")
        self.assertEqual(final["status"], "COMPLETED")
        self.assertIn("11,500.00 in cash in 2 payments on one day", final["content"])
        self.assertIn("Verma Tyres", final["content"])
        self.assertIn("77", final["content"])
        self.assertNotIn("Suresh: 10,000", final["content"])                       # exactly the limit is within it

    def test_tax_rates(self):
        final = self.ask("purchases.xlsx", book(Purchase=PURCHASES), "check gst rate matches tax on every bill")
        self.assertIn("G3 of Gama", final["content"])                              # 18% of 8,000 is 1,440, not 1,800
        self.assertNotIn("B7 of Beta", final["content"])

    def test_a_zip_is_listed_and_its_files_checked(self):
        pack = io.BytesIO()
        with zipfile.ZipFile(pack, "w") as z:
            z.writestr("Client 25/tb.xlsx", book(TB=TB_AGREES))
            z.writestr("Client 25/wages.xlsx", book(June=WAGES))
            z.writestr("Client 25/secret.rar", "x")
        final = self.ask("pack.zip", pack.getvalue(), "What is in this zip and does the trial balance tally?")
        self.assertEqual(final["status"], "COMPLETED")
        for part in ("tb.xlsx", "wages.xlsx", "secret.rar", "2,650,000.00"):
            self.assertIn(part, final["content"])

    def test_a_zip_that_cannot_be_opened_is_not_completed(self):
        final = self.ask("broken.zip", b"PK but not really", "What is in this zip?")
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("could not be read", final["content"])

    def test_a_check_the_file_does_not_allow_is_not_completed(self):
        rows = [r[:7] + r[8:] if len(r) > 7 else r for r in WAGES]                   # the same register without its ESI column
        final = self.ask("no_esi.xlsx", book(June=rows), "check PF and ESI")
        self.assertEqual(final["status"], "PARTIAL")
        self.assertIn("ESI", final["content"].split("\n\n")[0])


if __name__ == "__main__":
    unittest.main()
