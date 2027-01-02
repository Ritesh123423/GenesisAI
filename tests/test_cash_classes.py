"""Cash and bank balances under their heads: what is lent, what is tied up, how long a deposit was made for and how long it still runs. Made-up accounts; no model is asked."""

import io
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pandas as pd
import pytest
from openpyxl import load_workbook

sys.path[:0] = [str(Path(__file__).parent)]
from test_checker import saved  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_planner import InTheChat, ask, column, files, plan, sheet  # noqa: E402

from audit_agent.genesis import cash_class as heads  # noqa: E402
from audit_agent.genesis import checker  # noqa: E402
from audit_agent.genesis.cash_class import BOOK, BORROWINGS, CASH, LONG, OTHER  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402

YEAR_END = date(2026, 3, 31)


def under(*texts, balance=50000.0, ends=YEAR_END, **row):
    """(head, what is asked) of one account; the headings of its row as keywords."""
    fields = [("Account", t) for t in texts] + [(k.replace("_", " "), pd.Timestamp(v) if isinstance(v, str) and v[:2] == "20" else v) for k, v in row.items()]
    where, why, asked = heads.placed(list(texts), [balance], fields, ends)
    assert why or not (where or asked)
    return where, asked


class OneAccount(unittest.TestCase):
    def test_a_loan_is_one_only_below_nil_or_without_an_asset(self):
        for texts in (["FD under lien for a term loan"], ["Fixed deposit", "under lien for term loan"], ["Loan to employees"], ["Margin money for the OD limit"], ["Deposit pledged for CC"], ["Advance to staff"], ["Loan to a subsidiary"]):
            self.assertEqual(heads.why_not(texts, [90000.0]), "", texts)
            self.assertNotEqual(under(*texts)[0], BORROWINGS, texts)
            self.assertNotEqual(under(*texts)[0], CASH, texts)
        for texts in (["Term loan"], ["Cash credit"], ["Fixed rate term loan"], ["Term loan", "secured by FD under lien"], ["Loan to Nov 2027"], ["Bank OD"]):
            self.assertEqual(under(*texts), (BORROWINGS, "lent"), texts)
        self.assertEqual(under("Overdraft against fixed deposit", balance=-7000.5), (BORROWINGS, "lent"))
        self.assertEqual(under("Overdraft against fixed deposit"), ("", "which"), "the one or the other: only the user can tell")
        self.assertEqual(under("Loan to employees"), ("", "head"))

    def test_an_fd_under_lien_stays_an_asset(self):
        days = {"Date_of_deposit": "2025-09-01", "Maturity_Date": "2026-08-01"}
        self.assertEqual(under("FD under lien for a term loan", **days), (OTHER, ""))
        self.assertEqual(under("FD under lien for a term loan", **{**days, "Maturity_Date": "2027-08-01"}), (LONG, ""))
        self.assertEqual(under("FD under lien for a term loan", Date_of_deposit="2026-03-01", Maturity_Date="2026-05-01"), (OTHER, ""), "tied up, however short")
        for name in ("FD under lien for a term loan, 2 months", "FD under lien for a term loan"):
            self.assertEqual(under(name), ("", "due"), name)

    def test_a_deposit_for_longer_goes_by_the_time_left(self):
        """15 months with 4 left is current, 15 months with 14 left is not: the original maturity decides only what is a cash equivalent."""
        self.assertEqual(under("Fixed deposit", Date_of_deposit="2025-04-30", Maturity_Date="2026-07-30"), (OTHER, ""))
        self.assertEqual(under("Fixed deposit", Date_of_deposit="2026-02-28", Maturity_Date="2027-05-28"), (LONG, ""))
        for start, end, want in (("2026-01-10", "2026-04-10", CASH), ("2026-01-10", "2026-04-11", OTHER), ("2025-04-01", "2026-04-02", OTHER), ("2021-02-15", "2026-05-15", OTHER), ("2024-03-31", "2027-03-31", OTHER), ("2026-03-20", "2027-04-01", LONG)):
            for opened in ("Date_of_deposit", "FD_Date", "Opened_on", "Value_Date", "From"):
                self.assertEqual(under("Fixed deposit", Statement_Date="2026-03-31", **{opened: start, "Maturity_Date": end}), (want, ""), (opened, start, end))
        for length, want in (("15 months", OTHER), ("1 year 3 months", OTHER), ("2 years", LONG), ("400 days", OTHER), ("90 days", CASH)):          # the day it falls due follows from both
            self.assertEqual(under("Fixed deposit", FD_Date="2025-04-30", Tenure=length), (want, ""), length)
        self.assertEqual(under("Fixed deposit", FD_Date="2026-02-28", **{"Tenure_(months)": 15}), (LONG, ""))
        self.assertEqual(under("FD 30 Apr 2025 to 30 Jul 2026"), (OTHER, ""))
        self.assertEqual(under("FD maturing 28 May 2027"), (LONG, ""))

    def test_what_is_missing_is_asked(self):
        ended = {"Date_of_deposit": "2025-04-30", "Maturity_Date": "2026-07-30"}
        self.assertEqual(under("Fixed deposit", ends=None, **ended), ("", "ends"), "no balance sheet date")
        self.assertEqual(under("Fixed deposit", ends=None, Date_of_deposit="2026-02-01", Maturity_Date="2026-04-02"), (CASH, ""), "for a cash equivalent it does not matter")
        self.assertEqual(under("Fixed deposit", Date_of_deposit="2025-04-30"), ("", "both"))
        self.assertEqual(under("Fixed deposit 15 months"), ("", "due"))

    def test_the_original_maturity_decides_what_is_a_cash_equivalent(self):
        cash, later = (CASH, ""), ("", "due")                 # how long is left of it nobody can tell from its length alone
        for said, want in (("2 months", cash), ("3 months", cash), ("90 days", cash), ("91 days", cash), ("6 months", later), ("six months", later), ("12M", later), ("1 year", later), ("365 days", later), ("15 months", later),
                           ("1 year 1 day", later), ("1 yr 3 months", later), ("400 days", later), ("5 years", later), ("6 mahine", later)):
            self.assertEqual(under(f"Fixed deposit ({said})"), want, said)
            self.assertEqual(under("Fixed deposit", Tenure=said), want, said)
            self.assertEqual(under("Fixed deposit", Tenure=said, Maturity_Date="2026-04-05"), cash if want == cash else (OTHER, ""), said)
        self.assertEqual(under("Fixed deposit", **{"Tenure_(months)": 18}), later)
        self.assertEqual(under("Fixed deposit", **{"Period_in_days": 181}), later)

    def test_without_the_days_the_user_is_asked(self):
        self.assertEqual(under("Fixed deposit"), ("", "both"))
        self.assertEqual(under("Fixed deposit", Maturity_Date="2026-09-30"), (OTHER, ""), "made before the year end, it was made for more than 3 months")
        self.assertEqual(under("Fixed deposit", Statement_Date="2026-03-31", Maturity_Date="2026-05-30"), ("", "term"), "what is left is not what it was made for")
        self.assertEqual(under("Fixed deposit", Maturity_Date="2027-09-30"), (LONG, ""), "longer than 12 months whenever it was made")
        self.assertEqual(under("Fixed deposit 2 months", FD_Date="2025-01-05", Maturity_Date="2026-05-05"), ("", "term"), "the name and the days do not agree")
        for name in ("Savings deposit", "Current account", "Cash in hand", "Current account, no entry for 24 months", "Current account, cheques deposited daily", "चालू खाता"):
            self.assertEqual(under(name, Opened_on="2014-06-01"), (CASH, "plain"), name)
        self.assertEqual(under("Meera Bank 1107"), ("", ""), "nothing is said")

    def test_an_unpaid_dividend_account_is_another_bank_balance(self):
        for name in ("Unpaid dividend account 2022-23", "Meera Bank - Unclaimed Dividend A/c", "Final dividend A/c 2024", "Earmarked balance"):
            self.assertEqual(under(name), (OTHER, ""), name)
        self.assertEqual(under("Current account in which the dividend of our mutual funds is received"), (CASH, "plain"))

    def test_below_nil(self):
        self.assertEqual(under("Current account", balance=-1200.0), (BOOK, "book"))
        self.assertEqual(under("HDFC CC", balance=-1200.0), (BORROWINGS, "lent"))

    def test_which_period_an_answer_names(self):
        made, before, after = "It was made for 3 months or less", "It was made for longer and falls due on or before 31 Mar 2027", "It falls due after 31 Mar 2027"
        which_day = "On which day does it fall due? It matters whether that is after 31 Mar 2027."
        for answer, want in (("it was made for 90 days", 0), ("3 months or less", 0), ("15 Jan 2026 to 15 Apr 2026", 0), ("6 months", 1), ("1 Oct 2025 to 1 Apr 2026", 1), ("it falls due on 1 August 2026", 1), ("30.07.2026", 1), ("1 Jan 2026 to 1 May 2027", 2),
                             ("it matures on 28 May 2027", 2), ("18 months are left", 2), ("two years", which_day), ("over 12 months", which_day), ("more than 3 months", which_day), ("it was placed on 5 Jan 2026", which_day), ("yes", which_day),
                             ("2 months", "Was it made for 3 months or less?"), ("it falls due on 1 May 2026", "Was it made for 3 months or less?"), ("what is a deposit", None)):
            self.assertEqual(heads.option(answer, [made, before, after]), want, answer)
        for answer, want in (("yes", 0), ("3 months or less", 0), ("90 days", 0), ("no", 1), ("6 months", 1), ("more than 3 months", 1), ("18 months", 1), ("1 Dec 2024 to 1 Jun 2026", 1), ("who knows", None)):
            self.assertEqual(heads.option(answer, [made, before]), want, answer)
        for answer, want in (("6 months", 0), ("90 days", 0), ("1 June 2026", 0), ("31 March 2027", 0), ("1 April 2027", 1), ("14 months", 1), ("15 Jan 2026 to 15 Apr 2026", 0)):
            self.assertEqual(heads.option(answer, ["It falls due on or before 31 Mar 2027", after]), want, answer)
        for answer, want in (("31 March 2026", YEAR_END), ("31.03.2026", YEAR_END), ("balance sheet as at 31/3/2026", YEAR_END), ("FY 2025-26", YEAR_END), ("it falls due on 1 June 2026", None), ("I do not know", None)):
            self.assertEqual(heads.year_end_said(answer), want, answer)

    def test_a_trial_balance_keeps_its_other_heads(self):
        """Only what stands under cash is looked at where other heads stand in the column."""
        table = pd.DataFrame({"Ledger": ["Security deposit", "HDFC Current", "Sales", "FD 1 Jan 2026 to 30 Sep 2027"], "Head": ["Other financial assets (non-current)", CASH, "Revenue", CASH]})
        columns = [SimpleNamespace(name="Ledger", how="copy"), SimpleNamespace(name="Head", how="work out")]
        made = SimpleNamespace(table=table, main=None, sheet=SimpleNamespace(columns=columns), rows=SimpleNamespace(of=[]), period_end=None, named_end=YEAR_END, settled=set(), asked={}, notes=[], faults=[], typed={})
        heads.put_right(made)
        self.assertEqual(made.faults, [])
        self.assertEqual(list(table["Head"]), ["Other financial assets (non-current)", CASH, "Revenue", LONG])
        self.assertEqual((heads.missing(made), made.asked), ([], {}))

    def test_a_plain_account_is_no_borrowing_whatever_the_model_said(self):
        table = pd.DataFrame({"Account": ["Current 1", "Current 2, escrow", "Savings 3", "Buyers credit 4"], "Balance": [100.0, 200.0, 300.0, 400.0], "Head": [BORROWINGS, "Other bank balances", LONG, BORROWINGS]})
        made = SimpleNamespace(table=table, main=None, sheet=SimpleNamespace(columns=[SimpleNamespace(name=n, how=h) for n, h in (("Account", "copy"), ("Balance", "copy"), ("Head", "work out"))]), rows=SimpleNamespace(of=[]), period_end=None, named_end=YEAR_END, settled=set(), asked={},
                               notes=[], faults=[], typed={})
        heads.put_right(made)
        self.assertEqual((list(table["Head"]), made.settled, made.notes), ([CASH, OTHER, CASH, BORROWINGS], {("Head", 0), ("Head", 2)}, []), "what the names do not say stays with the second reading")

    def test_a_finished_workbook_is_held_to_it(self):
        rows = [["Account", "Date of deposit", "Maturity Date", "Balance per books", "Class"], ["Alpha FD 1", date(2025, 7, 1), date(2026, 1, 1), 500, "Cash and cash equivalents"], ["Beta FD 2", date(2026, 2, 1), date(2026, 4, 1), 700, "Cash and cash equivalents"],
                ["Gamma FD 3", date(2025, 2, 1), date(2026, 9, 1), 900, "Other bank balances"], ["Delta unpaid dividend", None, None, 40, "Cash & cash equivalents"], ["Eta FD under lien for term loan", date(2025, 7, 1), date(2026, 3, 1), 90, "Other bank balances"],
                ["Zeta FD 5", date(2026, 2, 28), date(2027, 5, 28), 60, "Other bank balances"]]

        def wrong(*title, sheet=rows):
            found = checker.against_files(saved(sheet), checker.Sources(Evidence(files(c=book(S=[*title, ["A", "B"], ["x", 1]])), quick=True))).wrong
            return [(w.split(" stands under")[0], w.rsplit("It belongs under “", 1)[-1].rstrip("”") if "under “" in w.rsplit("It belongs ", 1)[-1] else "elsewhere") for w in found]
        want = [("Alpha FD 1", OTHER), ("Delta unpaid dividend", OTHER), ("Zeta FD 5", LONG)]
        self.assertEqual(wrong(["Bank accounts as at 31 March 2026"], []), want, "the client's file names the balance sheet date")
        self.assertEqual(wrong(sheet=[["Period ended 31-03-2026"], [], *rows]), want, "the workbook names it")
        self.assertEqual(wrong(), [("Alpha FD 1", "elsewhere"), ("Delta unpaid dividend", OTHER)], "without it only what is no cash equivalent is sure")


ACCOUNTS = [["Kaveri Ceramics Ltd"], ["Bank accounts as at 31 March 2026"], [],
            ["Sl", "Account", "Nature", "Date of deposit", "Maturity Date", "Balance as per Books", "Balance as per Bank Statement"],
            [1, "Cash in hand", "Cash", None, None, 41250.5, 41250.5], [2, "Meera Bank 1107", "Current", None, None, 903400, 911000], [3, "Meera Bank 2203", "Current", None, None, -76500.25, 12400], [4, "HDFC 5501", "CC", None, None, -412000, -405000],
            [5, "Meera Bank FD 31", "Fixed deposit", date(2026, 2, 1), date(2026, 4, 2), 150000, 150000], [6, "Meera Bank FD 32", "Fixed deposit", date(2025, 12, 1), date(2026, 6, 1), 260000, 260000],
            [7, "Meera Bank FD 33", "Fixed deposit", date(2025, 11, 5), date(2027, 2, 5), 370000, 370000], [8, "HDFC FD 34", "FD under lien for a term loan", date(2025, 8, 1), date(2026, 8, 1), 480000, 480000],
            [9, "HDFC 5502", "Unpaid dividend account", None, None, 18600, 18600]]
WORDS = "make a working paper of the bank accounts of Kaveri Ceramics with the Ind AS 7 class of each"


class InTheReply(InTheChat):
    COLUMNS = (column("Account", "copy", "Account"), column("Nature", "copy", "Nature"), column("Balance per books", "copy", "Balance as per Books"), column("Balance per bank statement", "copy", "Balance as per Bank Statement"), column("Balance per confirmation", "leave blank"),
               column("Difference", rule="Balance per books - Balance per bank statement"), column("Ind AS 7 class", rule="'Other bank balances' if Nature is 'Fixed deposit', otherwise 'Cash and cash equivalents'"), column("W/P ref", "leave blank"), column("Remarks", "leave blank"))
    # what the model makes of it: it looks at the word deposit only
    RULE = {"lines": [{"when": [{"what": "Nature", "is": "is one of", "value": ["Fixed deposit"]}], "then": "Other bank balances"}], "otherwise": "Cash and cash equivalents"}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["kaveri.xlsx"] = cls.upload("kaveri.xlsx", book(Accounts=ACCOUNTS))
        cls.ids["open.xlsx"] = cls.upload("open.xlsx", book(Accounts=[*ACCOUNTS[:6], [3, "Meera Bank FD 41", "Fixed deposit", None, date(2026, 6, 1), 99000, 99000]]))
        cls.ids["started.xlsx"] = cls.upload("started.xlsx", book(Accounts=[*ACCOUNTS[:6], [3, "Meera Bank FD 42", "Fixed deposit", date(2025, 11, 28), None, 99000, 99000]]))
        cls.ids["undated.xlsx"] = cls.upload("undated.xlsx", book(Accounts=[ACCOUNTS[0], ["Bank accounts"], *ACCOUNTS[2:]]))
        cls.ids["same.xlsx"] = cls.upload("same.xlsx", book(Accounts=[*ACCOUNTS[:3], ACCOUNTS[3], *([n, "Meera Bank", kind, start, end, 1000 * n, 1000 * n] for n, kind, start, end in (
            (1, "Current", None, None), (2, "Fixed deposit", date(2025, 12, 1), date(2026, 6, 1)), (3, "Fixed deposit no 77", None, None)))]))
        cls.ids["below.xlsx"] = cls.upload("below.xlsx", book(Accounts=[*ACCOUNTS[:7], ACCOUNTS[9]]))

    def made(self, name):
        return self.say(WORDS, plan(wants="Bank accounts", asks=[ask(WORDS)], sheets=[sheet("Bank accounts", self.COLUMNS)]), *[self.RULE] * 4, names=(name,))[0]

    def classes(self, final):
        ws = load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]), data_only=True)["Bank accounts"]
        at = next(c for row in ws.iter_rows() for c in row if c.value == "Ind AS 7 class")
        first = next(c.column for c in ws[at.row] if c.value == "Account")
        return {ws.cell(r, first).value: ws.cell(r, at.column).value for r in range(at.row + 1, ws.max_row + 1) if ws.cell(r, first).value and ws.cell(r, first + 1).value}

    @pytest.mark.needs("sandbox")
    def test_every_account_goes_under_its_head(self):
        final = self.made("kaveri.xlsx")
        self.assertEqual(self.classes(final), {"Cash in hand": CASH, "Meera Bank 1107": CASH, "Meera Bank 2203": BOOK, "HDFC 5501": BORROWINGS, "Meera Bank FD 31": CASH, "Meera Bank FD 32": OTHER, "Meera Bank FD 33": OTHER, "HDFC FD 34": OTHER, "HDFC 5502": OTHER},
                         final["content"])
        for said in ("Ind AS 7 para 7 and Schedule III", "Meera Bank FD 33 was made on 05 Nov 2025 for more than 3 months and falls due on 05 Feb 2027, within 12 months of 31 Mar 2026", "Meera Bank 2203 has a negative balance (-76,500.25)", "HDFC 5501 is a cash credit account with a negative balance (-412,000.00)"):
            self.assertIn(said, final["content"])
        self.assertEqual(final["content"].count("Has the bank lent this money?"), 1)

    @pytest.mark.needs("sandbox")
    def test_a_copy_of_the_type_of_account_is_no_class(self):
        """The plan took the class over from the column that says what kind of account it is."""
        columns = [column("Ind AS 7 class", "copy", "Nature") if c["name"] == "Ind AS 7 class" else c for c in self.COLUMNS]
        with mock.patch.object(type(self), "COLUMNS", columns):
            final = self.made("below.xlsx")
        self.assertEqual(list(self.classes(final).values()), [CASH, CASH, BOOK, OTHER], final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_deposit_without_its_days_is_asked_and_never_completed(self):
        for answer, want in (("6 months", OTHER), ("it runs from 1 Dec 2024 to 1 Jun 2026", OTHER), ("3 months or less", CASH), ("yes", CASH), ("no", OTHER)):
            first = self.made("open.xlsx")
            self.assertEqual((first["status"], self.classes(first)["Meera Bank FD 41"]), ("PARTIAL", None), first["content"])
            self.assertIn("falls due on 01 Jun 2026 and the file does not say when it was made. Was it made for 3 months or less?", first["content"])
            final, _ = self.say(answer, names=(), session=first["session_id"])
            self.assertEqual((final["status"], self.classes(final)["Meera Bank FD 41"]), ("COMPLETED", want), (answer, final["content"]))
            self.assertNotIn("Still open", final["content"])

    @pytest.mark.needs("sandbox")
    def test_a_length_that_does_not_settle_it_is_asked_on(self):
        first = self.made("started.xlsx")
        self.assertEqual((first["status"], self.classes(first)["Meera Bank FD 42"]), ("PARTIAL", None), first["content"])
        again, _ = self.say("18 months", names=(), session=first["session_id"])
        self.assertIn("On which day does it fall due?", again["content"])
        self.assertNotEqual(again["status"], "COMPLETED")
        final, _ = self.say("28 May 2027", names=(), session=first["session_id"])
        self.assertEqual((final["status"], self.classes(final)["Meera Bank FD 42"]), ("COMPLETED", LONG), final["content"])

    @pytest.mark.needs("sandbox")
    def test_without_the_balance_sheet_date_it_is_asked_once(self):
        first = self.made("undated.xlsx")
        got = self.classes(first)
        self.assertEqual((first["status"], [got[f"Meera Bank FD {n}"] for n in (31, 32, 33)], got["HDFC FD 34"], got["HDFC 5502"]), ("PARTIAL", [CASH, None, None], None, OTHER), first["content"])
        self.assertEqual(first["content"].count("Which is the balance sheet date?"), 1, first["content"])
        final, _ = self.say("31 March 2026", names=(), session=first["session_id"])
        got = self.classes(final)
        self.assertEqual([got[f"Meera Bank FD {n}"] for n in (31, 32, 33)] + [got["HDFC FD 34"]], [CASH, OTHER, OTHER, OTHER], final["content"])
        self.assertNotIn("Which is the balance sheet date?", final["content"])

    @pytest.mark.needs("sandbox")
    def test_accounts_of_one_bank_are_told_apart(self):
        first = self.made("same.xlsx")
        self.assertIn("is left blank for Meera Bank Fixed deposit no 77, because", first["content"])
        final, _ = self.say("it falls due on 5 May 2027", names=(), session=first["session_id"])
        self.assertEqual(final["status"], "COMPLETED", final["content"])
        ws = load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]), data_only=True)["Bank accounts"]
        self.assertEqual([c.value for row in ws.iter_rows() for c in row if heads.head(c.value)][:3], [CASH, OTHER, LONG])

    @pytest.mark.needs("sandbox")
    def test_a_book_overdraft_is_asked_once(self):
        for answer, want in (("yes", BORROWINGS), ("no", BOOK)):
            first = self.made("below.xlsx")
            self.assertEqual(self.classes(first)["Meera Bank 2203"], BOOK, first["content"])
            final, _ = self.say(answer, names=(), session=first["session_id"])
            self.assertEqual(final["status"], "COMPLETED", final["content"])
            self.assertEqual(self.classes(final if final.get("artifacts") else first)["Meera Bank 2203"], want, final["content"])


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:      # the planner's own tests run in test_planner.py
    setattr(InTheReply, _name, None)
del InTheChat, _name

if __name__ == "__main__":
    unittest.main()
