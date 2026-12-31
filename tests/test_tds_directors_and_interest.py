"""TDS on what a company pays its directors and on interest, the source of every rate, and what follows when the tax is not made good.

All parties are made up. The figures were worked out by hand: 10% on a director's commission or fee from the first rupee, 10% on interest above
Rs 10,000 (Rs 50,000 from a bank, Rs 1,00,000 to a senior citizen); Rs 5,000, Rs 40,000 and Rs 50,000 up to 31 March 2025."""

import copy
import re
import sys
import tempfile
import unittest
from datetime import date as D
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse

from openpyxl import Workbook

sys.path[:0] = [str(Path(__file__).parent)]
from test_tds import COMPANY, HEADS, PERSON, InAFullReview, check  # noqa: E402

from audit_agent.agent import completion  # noqa: E402
from audit_agent.agent.engagement_assistant import EngagementAssistantService  # noqa: E402
from audit_agent.workpapers import checks, corrections, full_review, tds  # noqa: E402
from audit_agent.workpapers.procedures import Absent, Procedure  # noqa: E402

DAY = D(2025, 6, 1)
TEA = [D(2025, 6, 30), "Tea Stall", "", "Refreshments", 900, 0]
NAMED = ("section 40(a)(ia)", "30% of the expense", "section 201(1A)", "Form 3CD clauses 21(b) and 34", "CARO 3(vii)(a)")


def payments(*rows, **kw):
    """Each row: party, what for, amount, TDS; the PAN of a person unless a fifth value says otherwise."""
    return check([*([DAY, r[0], r[4] if len(r) > 4 else f"ABCP{chr(65 + n)}9999K", *r[1:4]] for n, r in enumerate(rows)), TEA], **kw)


class ADirectorIsNoBroker(unittest.TestCase):
    def test_a_commission_or_a_fee_is_under_194J_1_ba_in_whatever_words(self):
        for words in ("Director's commission", "Directors commission", "Commission to director", "Commission paid to non-executive directors on net profit", "commission to Mr Rao, Independent Director", "Sitting fees",
                      "Director sitting fee", "Fees for attending board meeting", "director ko commission diya", "sitting fee directors ko", "Remuneration to independent director", "Honorarium to nominee director", "Professional fees to director"):
            found, lines = payments(("A Rao", words, 400000, 8000))
            line = lines["A Rao"]
            self.assertEqual((line["section"], line["rate"], line["due"], line["short"]), ("194J(1)(ba)", "10%", 40000, 32000), words)
            self.assertNotIn("194H", " ".join(found.findings), words)
        _, lines = payments(("B Sen", "Sitting fees", 20000, 0), ("C Das", "Sitting fees", 20000, 2000))
        self.assertEqual([(v["due"], v["short"]) for v in (lines["B Sen"], lines["C Das"])], [(2000, 2000), (2000, None)])          # no limit: due from the first rupee

    def test_the_salary_of_a_director_is_under_192_and_no_shortfall_is_named(self):
        for words in ("Salary to whole-time director", "Director's salary", "MD salary", "Salary of Managing Director", "Remuneration to whole time director", "director ki salary", "Director bonus"):
            found, lines = payments(("C Das", words, 1800000, 0))
            line = lines["C Das"]
            self.assertEqual((line["section"], line["due"], line["short"], found.findings), ("192", None, None, []), words)
            self.assertRegex(line["result"], "^Under section 192; Salary: the tax follows from the income of the whole year", words)
            self.assertIn("1 salary of a director, not worked out here", found.answer)

    def test_what_the_file_leaves_open_is_asked_and_never_demanded(self):
        for words, why in (("Director's remuneration", "under section 192 when the director is an employee; the file does not say which"), ("Commission to whole-time director", "gets as salary is under section 192"),
                           ("Salary and commission to director", "salary and commission or fee stand together")):
            found, lines = payments(("D Pal", words, 600000, 0))
            self.assertEqual((lines["D Pal"]["section"], lines["D Pal"]["short"]), ("194J(1)(ba)", None), words)
            self.assertRegex(found.findings[0], r"^To confirm, D Pal \(194J\(1\)\(ba\)", words)
            self.assertIn(why, found.findings[0].casefold(), words) if why[0].islower() and why[:4] == "sala" else self.assertIn(why, found.findings[0], words)

    def test_the_post_may_stand_in_a_column_or_behind_the_name(self):
        heads = ["Date", "Party", "PAN", "Designation", "Nature", "Section", "Amount", "TDS deducted"]
        found, lines = check([[DAY, "A Rao", PERSON, "Independent Director", "Commission", "194H", 400000, 8000], [DAY, "B Sen", "ABCPS9999K", "Managing Director", "Salary", "192", 2400000, 500000],
                              [DAY, "G Lal", "ABCPL9999K", "Director", "Fees", "194C", 40000, 400], [DAY, "E Roy", "ABCPE9999K", "Sales Agent", "Commission", "194H", 300000, 6000],
                              [DAY, "F Jha", "ABCPF9999K", "Director", "Rent", "194I(b)", 900000, 90000], [DAY, "H Nair", "ABCPN9999K", "Director", "Commission", "194J", 50000, 5000]], heads=heads)
        self.assertEqual({k: (v["section"], v["short"]) for k, v in lines.items()},
                         {"A Rao": ("194J(1)(ba)", 32000), "B Sen": ("192", None), "G Lal": ("194J(1)(ba)", 3600), "E Roy": ("194H", None), "F Jha": ("194I(b)", None), "H Nair": ("194J(1)(ba)", None)})
        wrong = [f for f in found.findings if f.startswith("Section to check")]
        self.assertEqual(wrong, ["Section to check, A Rao: section 194H is named, while “Commission” is under section 194J(1)(ba) (commission or fee of a director).",
                                 "Section to check, G Lal: section 194C is named, while “Fees” is under section 194J(1)(ba) (commission or fee of a director)."])
        _, lines = payments(("A Rao (Director)", "Commission", 100000, 0), ("Mr B Sen, Managing Director", "Salary", 100000, 0))
        self.assertEqual([v["section"] for v in lines.values()], ["194J(1)(ba)", "192"])

    def test_a_register_with_a_column_for_each_payment(self):
        _, lines = check([["A Rao", PERSON, "Independent", 100000, 400000, 0, 50000], ["C Das", "ABCPD9999K", "Independent", 60000, 0, 0, 0], ["B Sen", "ABCPS9999K", "Whole-time", 0, 0, 2400000, 600000]],
                         title="Payments to directors for the year ended 31 March 2026", heads=["Name of Director", "PAN", "Category", "Sitting Fees", "Commission", "Salary", "TDS"], name="directors.xlsx")
        self.assertEqual({k: (v["section"], v["paid"], v["due"], v["short"]) for k, v in lines.items()}, {"C Das": ("194J(1)(ba)", 60000, 6000, 6000), "A Rao": ("194J(1)(ba)", 500000, 50000, None), "B Sen": ("192", 2400000, None, None)})
        found, _ = check([["B Sen", "ABCPS9999K", 500000, 2400000, 600000]] * 1 + [["A Rao", PERSON, 100000, 0, 10000]] * 1, title="Payments to directors for the year ended 31 March 2026",
                         heads=["Name of Director", "PAN", "Commission", "Salary", "TDS"], name="directors.xlsx")
        self.assertIn("B Sen (194J(1)(ba), commission or fee of a director): no TDS of its own shown on 500,000.00. The file has one figure of TDS for the salary and for the commission or fee together", " ".join(found.findings))
        self.assertNotIn("Short", " ".join(found.findings))

    def test_vouchers_say_it_in_the_account_or_in_the_narration(self):
        rows = []

        def voucher(number, narration, *legs):
            rows.extend([DAY, number, account, narration, debit, credit] for account, debit, credit in legs)
        voucher("J1", "Commission to Mr A Rao, independent director", ("Commission", 300000, None), ("TDS payable", None, 6000), ("A Rao", None, 294000))
        voucher("J2", "Salary for June, staff and director", ("Salaries", 600000, None), ("Salary payable", None, 600000))
        voucher("J3", "Being brokerage", ("Brokerage", 40000, None), ("Nita", None, 40000))
        voucher("J4", "Interest for the quarter", ("Interest on loan", 60000, None), ("Rakesh Shah", None, 60000))
        voucher("J5", "June", ("Salary to whole-time director", 200000, None), ("C Das", None, 200000))
        found, lines = check([], Ledger=[["Asha Traders Pvt Ltd"], ["General ledger 2025-26"], ["Date", "Voucher No", "Account", "Narration", "Debit", "Credit"], *rows])
        self.assertEqual({k: (v["section"], v["short"]) for k, v in lines.items()}, {"A Rao": ("194J(1)(ba)", 24000), "Rakesh Shah": ("194A", 6000), "Nita": ("194H", 800), "C Das": ("192", None)})
        self.assertIn("Salaries 600,000.00", found.basis)                      # the salaries of everybody stay out

    def test_a_director_in_the_words_is_not_always_paid(self):
        for words, kind in (("Commission to agents approved by director", "commission"), ("Audit fees approved by board of directors", "professional"), ("Legal fees paid for director's dispute", "professional"), ("Rent paid to director", "building"),
                            ("Interest on loan from director", "interest"), ("ROC fees for director KYC", ""), ("Travel of director", ""), ("Club membership fees of director", ""), ("Director General of Supplies fees", "")):
            self.assertEqual(tds.by_words(words), kind, words)
        _, lines = payments(("Directors Choice Travels", "Commission", 50000, 1000))
        self.assertEqual((lines["Directors Choice Travels"]["section"], lines["Directors Choice Travels"]["short"]), ("194H", None))


class InterestOtherThanOnSecurities(unittest.TestCase):
    def test_the_limit_for_anybody_but_a_bank(self):
        for day, limit in ((D(2025, 6, 1), 10000), (D(2024, 6, 1), 5000), (D(2026, 6, 1), 10000)):
            for paid, due in ((limit, None), (limit + 1, (limit + 1) / 10)):
                _, lines = check([[day, "R Shah", PERSON, "Interest on unsecured loan", paid, 0], [day, "Tea", "", "Tea", 10, 0]])
                self.assertEqual((lines["R Shah"]["due"], lines["R Shah"]["short"]), (due, due), (day, paid))
        for words in ("Interest on ICD", "Interest on deposits", "loan pe byaj", "Interest on rent deposit", "Interest on delayed payment to vendor", "Interest on working capital loan"):
            _, lines = payments(("K Jain", words, 90000, 0))
            self.assertEqual((lines["K Jain"]["section"], lines["K Jain"]["short"]), ("194A", 9000), words)

    HEAD = ["Depositor", "PAN", "Senior citizen", "Deposit", "Interest paid", "TDS"]

    def bank(self, year, *rows, name="The Sample Co-operative Bank Ltd", heads=None):
        return check([], Deposits=[[name], [f"Interest paid on deposits, year ended 31 March {year}"], heads or self.HEAD, *rows])

    def test_a_bank_has_its_own_limits_and_a_senior_citizen_another(self):
        for name in ("The Sample Co-operative Bank Ltd", "Sample Bank", "Bank of Pune"):
            for year, plain, senior in ((2026, 50000, 100000), (2025, 40000, 50000)):
                _, lines = self.bank(year, ["R Shah", PERSON, "Yes", 900000, senior, 0], ["S Shah", "ABCPS9999K", "Yes", 900000, senior + 10, 0], ["K Jain", "ABCPJ9999K", "No", 900000, plain, 0], ["L Jain", "ABCPL9999K", "No", 900000, plain + 10, 0], name=name)
                self.assertEqual({k: v["due"] for k, v in lines.items()}, {"R Shah": None, "S Shah": senior / 10 + 1, "K Jain": None, "L Jain": plain / 10 + 1}, (name, year))

    def test_an_age_the_file_does_not_say_is_asked_for(self):
        heads = [h for h in self.HEAD if h != "Senior citizen"]
        found, lines = self.bank(2026, ["R Shah", PERSON, 900000, 70000, 0], ["S Shah", "ABCPS9999K", 900000, 120000, 0], ["Zed Pvt Ltd", COMPANY, 900000, 70000, 0], heads=heads)
        self.assertEqual({k: v["short"] for k, v in lines.items()}, {"R Shah": None, "S Shah": 12000, "Zed Pvt Ltd": 7000})            # above both limits, and no person
        self.assertIn("the limit is 100,000.00 for a senior citizen and 50,000.00 for anybody else", " ".join(found.findings).replace("The limit", "the limit"))

    def test_no_tax_on_interest_paid_to_a_bank_and_no_demand_without_a_name(self):
        found, lines = payments(("State Bank of India", "Interest on term loan", 990000, 0, ""), ("LIC of India", "Interest on loan", 90000, 0, ""), ("", "Interest on term loan", 990000, 0, ""), ("Sunrise Finance Ltd", "Interest on loan", 90000, 9000, COMPANY),
                                ("K Jain", "Interest on deposit, Form 15G received", 90000, 0), ("L Jain", "Interest on deposit, Form 15H not received", 90000, 0))
        self.assertEqual({k: v["short"] for k, v in lines.items()}, {"State Bank of India": None, "LIC of India": None, "No party named: Interest on term loan": None, "Sunrise Finance Ltd": None, "K Jain": None, "L Jain": 9000})
        self.assertRegex(lines["State Bank of India"]["result"], "^No tax due; no tax is deducted on interest paid to a bank")
        self.assertTrue(any(f.startswith("To confirm, No party named") and "does not name who the interest was paid to" in f for f in found.findings), found.findings)
        self.assertIn("the declaration in Form 15G or 15H is to be seen", lines["K Jain"]["result"])

    def test_interest_that_is_none_of_this_section(self):
        for words in ("Interest on late payment of GST", "Interest on TDS", "interest received on FD", "Interest on debentures", "Interest on partner's capital", "Interest u/s 234B", "GST interest", "Interest income", "Interest free loan",
                      "Interest for delay in deposit of provident fund"):
            self.assertEqual(tds.by_words(words), "", words)

    def test_a_list_of_loans_taken_and_one_of_deposits_made(self):
        heads = ["Lender", "PAN", "Loan amount", "Rate of interest", "Interest paid", "TDS deducted"]
        rows = [["Rakesh Shah", PERSON, 1000000, "12%", 120000, 0], ["Meena Jain", "ABCPJ9999K", 80000, "12%", 9600, 0], ["HDFC Bank Ltd", "AAACH2702H", 9000000, "9%", 810000, 0]]
        _, lines = check(rows, title="Unsecured loans and interest paid 2025-26", heads=heads, name="loans.xlsx")
        self.assertEqual({k: (v["paid"], v["short"]) for k, v in lines.items()}, {"Rakesh Shah": (120000, 12000), "Meena Jain": (9600, None), "HDFC Bank Ltd": (810000, None)})
        found, _ = check([r[:-1] for r in rows], title="Unsecured loans and interest paid 2025-26", heads=heads[:-1], name="loans.xlsx")
        self.assertIn("Rakesh Shah (194A, 10% of 120,000.00: 12,000.00)", found.unable["tds"])
        for title, heads in (("Fixed deposits", ["Bank", "FD No", "Principal", "Interest earned", "TDS on interest"]), ("Loans given to staff", ["Name", "No", "Loan", "Interest received", "TDS"]), ("Loans and advances", ["Borrower", "No", "Loan", "Interest charged", "TDS"])):
            found, _ = check([["Bank of Pune", "F1", 900000, 60000, 6000]] * 3, title=title, heads=heads, name="file.xlsx")
            self.assertFalse(found and found.findings, title)

    def test_a_correction_may_name_the_section(self):
        self.assertTrue(any(re.search(pattern, "you missed 194A", re.I) for row in vars(corrections).values() if isinstance(row, (tuple, list)) for x in row
                            if isinstance(x, tuple) and x and x[0] == "tds" for pattern in x[1:2]))


class WhereTheLawIsFrom(unittest.TestCase):
    OFFICIAL = re.compile(r"(?:^|\.)(?:gov\.in|nic\.in)$")

    def test_every_head_of_every_year_has_a_primary_source_and_none_is_a_blog(self):
        law = tds.law()
        for period in law["periods"]:
            for key, rule in period["heads"].items():
                self.assertTrue(rule["law"].startswith("section "), (period["year"], key))
                self.assertTrue(tds.primary(period, key), (period["year"], key))
            for name in [*period["if_short_from"], *(n for r in period["heads"].values() for n in r["from"]), *law["without_pan"]["from"], *period.get("without_pan", {}).get("from", [])]:
                self.assertIn(name, law["sources"])
        for name, source in law["sources"].items():
            self.assertRegex(urlparse(source["url"]).hostname, self.OFFICIAL, name)
            self.assertTrue(source["title"] and source["by"] and source["says"] and source["read_on"], name)
        self.assertNotRegex(tds.RATES.read_text(encoding="utf-8"), "tdsman|taxguru|cleartax")

    def test_the_year_of_the_new_act_says_since_when_and_what_is_to_be_checked(self):
        found, lines = check([[D(2026, 6, 1), "R Shah", PERSON, "Interest on unsecured loan", 90000, 0], [D(2026, 6, 1), "A Rao", "ABCPA9999K", "Director's commission", 90000, 0], [D(2026, 6, 1), "Steel Mart", COMPANY, "Purchase of goods", 6000000, 1000]],
                             title="Expenses for the year ended 31 March 2027")
        self.assertEqual({k: v["section"] for k, v in lines.items()}, {"R Shah": "393(1) Sl. 5(iii), before 194A", "A Rao": "393(1) Sl. 6(iii), before 194J(1)(ba)", "Steel Mart": "393(1) Sl. 8(ii), before 194Q"})
        self.assertIn("The Income-tax Act 2025 applies to what is paid or credited from 1 April 2026", found.basis)
        self.assertRegex(" ".join(found.limits), r"To check for 2026-27: .*8\(ii\).*section 398\(3\)")
        said = checks.reply([found])
        self.assertIn("_Limitation: To check for 2026-27:", said)
        before, _ = payments(("R Shah", "Interest on loan", 90000, 9000))
        self.assertNotIn("To check", " ".join(before.limits))
        self.assertEqual(len(before.limits), 1)                                # that the official pages were seen in extracts only

    def test_a_to_check_note_stands_on_the_workpaper_as_a_limitation(self):
        found = InAFullReview("test_a_sheet_of_its_own").review(expenses=[["Asha Traders Pvt Ltd"], ["Expenses for the year ended 31 March 2027"], HEADS, [D(2026, 6, 1), "Steel Mart", COMPANY, "Purchase of goods", 6000000, 0], [D(2026, 6, 2), "Tea", "", "Tea", 10, 0]])
        sheet = InAFullReview("test_a_sheet_of_its_own").said(found, "TDS")
        self.assertIn("Limitation: To check for 2026-27: Sl. No. 8(ii)", sheet)

    def without_a_source(self):
        law = copy.copy(tds.law())
        law["periods"] = copy.deepcopy(law["periods"])
        law["sources"] = {**law["sources"], "chart": {"title": "Rate chart", "by": "A blog", "kind": "chart", "url": "https://example.com/rates", "says": "", "read_on": "2026-12-31"}}
        law["periods"][1]["heads"]["commission"]["from"] = ["chart"]
        return mock.patch.object(tds, "law", lambda: law)

    def test_a_rate_without_a_primary_source_is_not_completed_work(self):
        rows = [("Nita Shah", "Commission", 30000, 600), ("Rao Legal", "Legal fees", 60000, 6000)]
        found, _ = payments(*rows)
        self.assertEqual(found.unable, {})
        with self.without_a_source():
            found, _ = payments(*rows)
        self.assertRegex(found.unable["tds"], "^no Act, Finance Act or notification is held as the source of the rate for commission or brokerage, 2025-26")
        self.assertNotIsInstance(found.unable["tds"], Absent)
        self.assertEqual(self.status(found), "PARTIAL")

    def status(self, *found):
        prepared = SimpleNamespace(work=completion.Work(request="check the TDS on these payments", vouched="the program"), inventory=[])
        EngagementAssistantService._declare(prepared, SimpleNamespace(procedures=list(found)))
        return completion.settle({"status": "COMPLETED", "content": "x"}, prepared.work, True)["status"]

    def test_work_done_in_part_is_partial_and_work_done_is_completed(self):
        whole, _ = payments(("Rao Legal", "Legal fees", 60000, 6000))
        self.assertEqual(self.status(whole), "COMPLETED")
        part, _ = check([[D(2023, 5, 5), "Mehta", COMPANY, "Consultancy", 80000, 0], [DAY, "Mehta", COMPANY, "Consultancy", 80000, 8000], TEA])
        self.assertEqual(self.status(part), "PARTIAL")
        self.assertEqual(self.status(Procedure("tds", "TDS on payments", "x", [], [], covers=("tds",), unable={"tds": Absent("nothing of it here")})), "COMPLETED")


class AskedForByItself(unittest.TestCase):
    """"Check the TDS" is answered by the rates of the law and not by the judgement of the model."""

    def file(self):
        wb = Workbook()
        for row in [["Kaveri Tools Pvt Ltd"], ["Payments for the year ended 31 March 2026"], HEADS, [DAY, "Ira Menon", PERSON, "Commission to non-executive director", 500000, 10000], [DAY, "Tara Bose", "AAAPB3333C", "Salary to whole-time director", 2400000, 520000],
                    [DAY, "Omkar Finance Ltd", COMPANY, "Interest on inter corporate deposit", 300000, 30000], [DAY, "Metro Movers", "", "Refreshments", 1200, 0]]:
            wb.active.append(row)
        path = Path(tempfile.mkdtemp()) / "payments.xlsx"
        wb.save(path)
        return [(path, path.name)]

    def test_the_check_answers_in_whatever_words(self):
        for request in ("Check the TDS on these payments", "TDS check karo in payments par", "payments par TDS sahi kata hai ya nahi", "is TDS deducted correctly?", "Verify the tax deducted at source under section 194J", "check TDS on director and interest payments"):
            done = checks.perform(request, self.file())
            self.assertIsNotNone(done, request)
            self.assertEqual([p.kind for p in done.procedures], ["tds"], request)
            said = checks.reply(done.procedures)
            self.assertIn("Ira Menon (194J(1)(ba), commission or fee of a director): TDS of 10,000.00 deducted, 50,000.00 due at 10%", said, request)
            self.assertIn("_Limitation: ", said, request)

    def test_a_table_of_tds_is_not_this_check(self):
        for request in ("Show TDS by party", "total TDS deducted party wise", "add a column for TDS at 10%"):
            self.assertIsNone(checks.perform(request, self.file()), request)


class WhatFollowsFromAShortfall(unittest.TestCase):
    def test_every_shortfall_names_it_on_its_line_and_in_the_finding(self):
        found, _ = payments(("A Rao", "Director's commission", 400000, 8000), ("R Shah", "Interest on loan", 90000, 0), ("Mehta", "Audit fees", 80000, 1600), ("Nita", "Brokerage", 40000, 0), ("Om", "Office rent", 90000, 0), ("Ravi", "Labour charges", 50000, 0),
                            ("Steel Mart", "Purchase of raw material", 6000000, 0), ("Good", "Legal fees", 60000, 6000), ("Small", "Legal fees", 6000, 0))
        self.assertEqual(found.columns[-1], "If not made good")
        short = [r for r in found.rows if r[9]]
        self.assertEqual(len(short), 7)
        for row in short:
            for words in NAMED:
                self.assertIn(words, row[-1], row[0])
        self.assertEqual([r[-1] for r in found.rows if not r[9]], [None, None])
        said = [f for f in found.findings if "Short:" in f or f.startswith("In total")]
        self.assertEqual(len(said), 8)
        for line in said:
            for words in NAMED:
                self.assertIn(words, line)

    def test_the_chat_does_not_cut_it_off(self):
        found, _ = check([[D(2026, 6, 1), "The Very Long Name of a Company in Pune Private Limited", COMPANY, "Interest on unsecured loan", 90000000, 0], [D(2026, 6, 1), "Tea", "", "Tea", 10, 0]], title="Expenses for the year ended 31 March 2027")
        self.assertEqual(full_review._short(found.findings[0]), found.findings[0])

    def test_a_wrong_section_that_would_ask_for_more_names_it_too(self):
        found, _ = check([[DAY, "Mehta", COMPANY, "194C", "Audit fees", 80000, 1600], [DAY, "Rao", PERSON, "194J(b)", "Fees", 80000, 8000], [DAY, "Shah", "ABCPS9999K", "194J(b)", "Fees", 80000, 8000]], heads=["Date", "Party", "PAN", "Section", "Nature", "Amount", "TDS deducted"])
        line = next(f for f in found.findings if f.startswith("Section to check, Mehta"))
        for words in NAMED:
            self.assertIn(words, line)

    def test_the_new_act_names_its_own_sections_and_the_ones_before(self):
        found, _ = check([[D(2026, 6, 1), "R Shah", PERSON, "Interest on unsecured loan", 90000, 0], [D(2026, 6, 1), "Tea", "", "Tea", 10, 0]], title="Expenses for the year ended 31 March 2027")
        for words in ("section 35(b) of the Act of 2025", "section 398(3)", "Form No. 26", *(NAMED[i] for i in (0, 2, 3, 4))):
            self.assertIn(words, found.findings[0])


if __name__ == "__main__":
    unittest.main()
