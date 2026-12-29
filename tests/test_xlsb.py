"""Binary Excel workbooks (.xlsb) are read as tables on every path, and the cash and bank paper is made from one. The model is scripted."""

import io
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

import pytest

sys.path[:0] = [str(Path(__file__).parent)]
from openpyxl import load_workbook  # noqa: E402
from test_checks_and_status import book  # noqa: E402
from test_corrections import fills  # noqa: E402
from test_planner import GREEN, InTheChat, ask, column, plan, sheet  # noqa: E402
from xlsb_file import BANKS, bank_accounts, xlsb  # noqa: E402

from audit_agent.data import loader  # noqa: E402
from audit_agent.genesis.evidence import Evidence  # noqa: E402
from audit_agent.platform import datasets  # noqa: E402
from audit_agent.tools import parser  # noqa: E402

WORDS = "with the help of this create a workpaper for cash & cash equivalent bank balance portion and also add a column for balance confirmation and make the header color green"
BOOKS, STATEMENT = sum(r[5] for r in BANKS[4:]), sum(r[6] for r in BANKS[4:])


class ReadAsATable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.path = Path(tempfile.mkdtemp()) / "banks.xlsb"
        cls.path.write_bytes(bank_accounts())

    def test_the_parser_finds_the_heading_under_the_titles(self):
        got = parser.parse_tabular_file(str(self.path))
        self.assertEqual((got["row_count"], got["header_row"], got["columns"]), (4, 4, BANKS[3]))
        self.assertEqual([r["Balance as per Books"] for r in got["records"]], [r[5] for r in BANKS[4:]])
        self.assertEqual(got["records"][0]["Statement Date"], datetime(2026, 3, 31))
        self.assertEqual(got["records"][2]["Account No"], "000405512876", "the noughts in front of an account number stay")

    def test_the_same_table_as_xlsx_reads_the_same(self):
        other = self.path.with_suffix(".xlsx")
        other.write_bytes(book(Control_chart=[[datetime(v.year, v.month, v.day) if hasattr(v, "year") else v for v in r] for r in BANKS]))
        self.assertEqual([list(r.values()) for r in parser.parse_tabular_file(str(other))["records"]], [list(r.values()) for r in parser.parse_tabular_file(str(self.path))["records"]])

    def test_the_planner_sees_figures_dates_and_names(self):
        frame = next(iter(Evidence(self.path.parent, quick=True).frames.values()))
        self.assertEqual((len(frame.df), frame.kinds["Balance as per Books"], frame.kinds["Statement Date"], frame.letters["Balance as per Books"]), (4, "number", "date", "F"))

    def test_datasets_take_it_too_and_say_when_a_sheet_is_hidden(self):
        self.assertIn(".xlsb", datasets.TABULAR)
        two = self.path.parent / "two.xlsb"
        two.write_bytes(xlsb(Shown=[["Bank", "Balance"], ["Alpha", 10], ["Beta", 20.5]], hidden_notes=[["Bank", "Limit"], ["Alpha", 5]]))
        shown, hidden = loader.iter_tables(two)
        self.assertEqual([[v for v in r] for _, r in shown.rows()], [["Alpha", 10], ["Beta", 20.5]])
        self.assertEqual(([w["code"] for w in shown.warnings if w["code"] == "hidden_sheet"], [w["code"] for w in hidden.warnings if w["code"] == "hidden_sheet"]), ([], ["hidden_sheet"]))
        two.unlink()


class TheCashAndBankPaper(InTheChat):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.ids["banks.xlsb"] = cls.upload("banks.xlsb", bank_accounts())

    @pytest.mark.needs("sandbox")
    def test_the_request_of_the_brief(self):
        columns = (column("Bank and account", rule="Bank Name and Account No"), column("Balance per books", "copy", "Balance as per Books"), column("Balance per bank statement", "copy", "Balance as per Bank Statement"),
                   column("Balance per confirmation", "leave blank"), column("Difference", rule="Balance per books - Balance per bank statement"),
                   column("Ind AS 7 class", rule="'Borrowings' if Account Type is 'Cash credit', 'Other bank balances' if Account Type is 'Fixed deposit (6 months)', otherwise 'Cash and cash equivalents'"),
                   column("W/P ref", "leave blank"), column("Remarks", "leave blank"))
        rule = {"lines": [{"when": [{"what": "Account Type", "is": "is one of", "value": ["Cash credit"]}], "then": "Borrowings"},
                          {"when": [{"what": "Account Type", "is": "is one of", "value": ["Fixed deposit (6 months)"]}], "then": "Other bank balances"}], "otherwise": "Cash and cash equivalents"}
        final, model = self.say(WORDS, plan(wants="Cash and bank balances", asks=[ask(WORDS[:97]), ask("add a column for balance confirmation"), ask("make the header color green")], sheets=[sheet("Cash and bank", columns)],
                                            looks=[{"words": "make the header color green", "part": "header", "do": "fill", "value": "green", "at": ""}]), *[rule] * 4, names=("banks.xlsb",))
        wb = load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]), data_only=True)
        ws = wb["Cash and bank"]
        head = next(c for row in ws.iter_rows() for c in row if c.value == "Bank and account")
        names = [ws.cell(head.row, c).value for c in range(head.column, head.column + 9)]
        rows = [dict(zip(names, [ws.cell(head.row + n, head.column + c).value for c in range(9)])) for n in range(1, 6)]
        for wanted in ("Balance per books", "Balance per bank statement", "Balance per confirmation", "Difference", "Ind AS 7 class", "W/P ref", "Remarks"):
            self.assertIn(wanted, names, final["content"])
        self.assertEqual([r["Balance per books"] for r in rows[:4]], [r[5] for r in BANKS[4:]])
        self.assertEqual([r["Difference"] for r in rows[:4]], [-25700, 0, 14000, 0])
        self.assertEqual({r["Balance per confirmation"] for r in rows[:4]}, {None})
        self.assertEqual((rows[4]["Balance per books"], rows[4]["Balance per bank statement"]), (BOOKS, STATEMENT))
        self.assertEqual(fills(load_workbook(io.BytesIO(self.raw("GET", final["artifacts"][0]["download_url"])[2]))["Cash and bank"]), {GREEN})
        self.assertIn("agrees with “Balance as per Books” in banks.xlsb", final["content"])


for _name in [n for n in dir(InTheChat) if n.startswith("test_")]:      # the planner's own tests run in test_planner.py
    setattr(TheCashAndBankPaper, _name, None)
del InTheChat, _name

if __name__ == "__main__":
    unittest.main()
