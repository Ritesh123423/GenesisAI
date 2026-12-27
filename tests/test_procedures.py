"""The audit procedures find the errors planted in client files of many kinds (tests/client_files.py)."""

from __future__ import annotations

import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from client_files import ALL  # noqa: E402

from audit_agent.workpapers.readers import inputs, num  # noqa: E402


def _run(name):
    folder = Path(tempfile.mkdtemp())
    book, planted = ALL[name]()
    book.save(folder / "client.xlsx")
    data = inputs(folder)
    found = data.procedures()
    return data, found, "\n".join(f for p in found for f in p.findings), planted


class ReadingTests(unittest.TestCase):
    def test_ledger_balances_with_dr_and_cr(self):
        self.assertEqual(num("17970460.05 Dr"), 17970460.05)
        self.assertEqual(num("1,200 Cr"), -1200.0)

    def test_period_end_from_titles(self):
        for name in ALL:
            data, *_ = _run(name)
            self.assertEqual(data.period_end, dt.date(2026, 3, 31), name)

    def test_registers_are_listings_not_statements(self):
        for name in ALL:
            data, *_ = _run(name)
            self.assertEqual(data.statements, [], name)
            self.assertTrue(data.tables, name)


class PlantedErrorTests(unittest.TestCase):
    def test_fixed_assets(self):
        _, _, text, _ = _run("fixed assets")
        self.assertIn("Closing Cost is not Opening Cost + Additions − Deletions on 1 row(s): FA-007 Asset 7", text)
        self.assertIn("Asset 19", text)

    def test_inventory(self):
        _, _, text, _ = _run("inventory")
        self.assertIn("Value is not Qty × Rate on 1 row(s): SKU0011 Item 11", text)
        self.assertIn("negative Qty: SKU0023 Item 23", text)
        self.assertIn("SKU0005 Item 5 (30/06/2023); SKU0006 Item 6 (30/06/2023)", text)

    def test_sales_register(self):
        _, _, text, _ = _run("sales register")
        self.assertIn("GST Amount is not Taxable Value × GST Rate / 100 on 1 row(s)", text)
        self.assertIn("INV/30, INV/31", text)
        self.assertIn("more than once", text)

    def test_payroll(self):
        _, _, text, _ = _run("payroll")
        self.assertIn("Employee 9", text)
        self.assertIn("PF is not 0.12 × Basic on 1 row(s): E014 Employee 14", text)

    def test_trial_balance(self):
        _, _, text, _ = _run("trial balance")
        self.assertIn("differ by -12,345.00", text)

    def test_bank_reconciliation(self):
        _, found, text, _ = _run("bank")
        rec = next(p for p in found if p.kind == "reconciliation")
        self.assertAlmostEqual(rec.figures["unexplained"], 0, places=2)
        self.assertIn("Party 12", text)
        self.assertIn("Party 35", text)
        self.assertIn("Bank charges", text)

    def test_trade_payables(self):
        _, _, text, _ = _run("trade payables")
        self.assertIn("on 1 row(s): Vendor 4", text)
        self.assertIn("Vendor 20 -45,000.00", text)

    def test_borrowings(self):
        _, _, text, _ = _run("borrowings")
        self.assertIn("Interest for the year is not Opening Balance × Interest Rate % / 100 on 1 row(s): Term loan 3", text)

    def test_no_relation_is_reported_twice_or_from_empty_columns(self):
        for name in ALL:
            _, found, _, _ = _run(name)
            for p in found:
                if p.kind != "consistency":
                    continue
                relations = [r[0] for r in p.rows if " = " in str(r[0])]
                self.assertEqual(len(relations), len(set(relations)), name)
                self.assertFalse(any("Drawn" in r for r in relations), relations)


class EngineWritesProceduresTests(unittest.TestCase):
    def test_the_procedures_sheet_is_written_and_passes_the_checker(self):
        from audit_agent.workpapers import checker, maker
        for name in ("sales register", "bank", "fixed assets"):
            data, found, _, _ = _run(name)
            path = maker._add_procedures(None, found, data)
            result = checker.check(path, data, request=f"make the {name} working paper")
            self.assertEqual(result.faults, [], name)

    def test_an_empty_workpaper_is_rejected(self):
        from openpyxl import Workbook

        from audit_agent.workpapers import checker
        data, *_ = _run("inventory")
        book = Workbook()
        book.active.append(["ACME LIMITED"])
        book.active.append(["Cross-checks"])
        path = Path(tempfile.mkdtemp()) / "wp.xlsx"
        book.save(path)
        faults = checker.check(path, data, request="make the inventory working paper").faults
        self.assertTrue(any("empty of work" in f for f in faults), faults)


if __name__ == "__main__":
    unittest.main()
