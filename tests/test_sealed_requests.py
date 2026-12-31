"""The sealed requests stay sealed: no request, and no longer piece of one, stands in the repository, the runner does not ask a text that was
changed, and the answers come from the files alone. What needs the texts is Blocked where they are not (they are on one computer only)."""

import hashlib
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "benchmark"), str(ROOT)]
import sealed  # noqa: E402
import sealed_files  # noqa: E402
import sealed_files_2  # noqa: E402

PIECE = 7        # so many words in a row from one request are no chance in the application
NUMBERS = {1: list(range(1, 26)), 2: list(range(26, 51))}      # of each set
ELSEWHERE = 9    # and so many in any other file: the headings of a made-up register can stand in the same order in two places


def _words(text):
    return re.findall(r"[^\W_]+[\u0900-\u097f]*", text.casefold())


def _kept_by_git():
    """The files git keeps or would keep."""
    out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, check=True).stdout.decode()
    return [ROOT / name for name in out.split("\0") if name and (ROOT / name).is_file()]


class TheSeals(unittest.TestCase):
    """With requests made up for this test."""
    TEXTS = {1: "count the red boxes", 2: "and the blue ones | too", 3: "लाल डिब्बे गिनो"}

    def write(self, texts=None, sealed_as=None):
        folder = Path(tempfile.mkdtemp())
        page, local = folder / "SEALED.md", folder / "texts.md"
        page.write_text("| No. | File | SHA-256 of the request |\n|---|---|---|\n" + "".join(f"| {n} | boxes.xlsx | {hashlib.sha256(q.encode()).hexdigest()} |\n" for n, q in (sealed_as or self.TEXTS).items()), encoding="utf-8")
        if texts is not None:
            local.write_text("| No. | Request |\n|---|---|\n" + "".join(f"| {n} | {q} |\n" for n, q in texts), encoding="utf-8")
        return page, local

    def test_the_texts_come_back_when_they_are_the_sealed_ones(self):
        self.assertEqual(sealed.requests(*self.write(self.TEXTS.items())), [(n, "boxes.xlsx", q) for n, q in self.TEXTS.items()])

    def test_a_changed_missing_or_added_request_is_refused(self):
        rows = list(self.TEXTS.items())
        for texts, why in ((None, "not on this computer"), ([(1, "count the red boxes."), *rows[1:]], "request 1 is not"), ([(1, "Count the red boxes"), rows[1], (3, "x")], "request 1, 3 is not"), (rows[:2], "does not hold the 3 requests"),
                           ([*rows, (4, "one more")], "does not hold the 3 requests"), ([*rows, rows[0]], "each once"), ([(1, rows[1][1]), (2, rows[0][1]), rows[2]], "request 1, 2 is not")):
            with self.assertRaisesRegex(sealed.SealBroken, why):
                sealed.requests(*self.write(texts))
        page, local = self.write(rows)
        page.write_text("nothing", encoding="utf-8")
        with self.assertRaises(sealed.SealBroken):
            sealed.requests(page, local)

    def test_the_runner_stops_before_it_does_anything(self):
        page, local = self.write([(1, "something else"), *list(self.TEXTS.items())[1:]])
        out = Path(tempfile.mkdtemp()) / "out"
        code = f"import sys; sys.path[:0]=[{str(ROOT / 'benchmark')!r}]; import sealed; sealed.requests.__defaults__ = tuple(map(sealed.Path, {[str(page), str(local)]!r})); sys.argv = ['sealed.py', '--only', '2', '--out', {str(out)!r}]; sealed.main()"
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("Not run: the text of request 1 is not the one that was sealed.", done.stderr)
        self.assertFalse(out.exists())

    def test_the_repository_holds_numbers_files_and_hashes_only(self):
        self.assertEqual(set(sealed.SETS), set(NUMBERS))
        for n, (page, texts, _) in sealed.SETS.items():
            self.assertEqual([number for number, _, _ in sealed.seals(page)], NUMBERS[n])
            rows = [line for line in page.read_text(encoding="utf-8").splitlines() if re.match(r"\| \d", line)]
            self.assertEqual(len(rows), 25)
            for row in rows:
                self.assertRegex(row, r"^\| \d+ \| (?:[a-z0-9_]+\.(?:xlsx|csv)|↳) \| [0-9a-f]{64} \|$")
            name = str(texts.relative_to(ROOT))
            self.assertIn(f"/{name}", (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines())
            self.assertNotIn(texts, _kept_by_git())


class Sealed(unittest.TestCase):
    @pytest.mark.needs("file:benchmark/sealed_requests.local.md")
    def test_no_request_and_no_longer_piece_of_one_stands_in_the_repository(self):
        self.nowhere(1)

    @pytest.mark.needs("file:benchmark/sealed_requests_2.local.md")
    def test_nor_does_one_of_the_second_set(self):
        self.nowhere(2)

    def nowhere(self, which):
        page, texts, _ = sealed.SETS[which]
        asked = sealed.requests(page, texts)
        self.assertEqual([n for n, _, _ in asked], NUMBERS[which])
        held = {str(p.relative_to(ROOT)): " " + " ".join(_words(p.read_text(encoding="utf-8", errors="ignore"))) + " "
                for p in _kept_by_git() if "vendor" not in p.parts and p.suffix in (".py", ".md", ".json", ".js", ".html", ".css", ".txt", ".yml", ".yaml", ".sql", ".csv")}
        self.assertGreater(len(held), 50)
        found = []
        for number, _, request in asked:
            words = _words(request)
            for name, text in held.items():
                size = PIECE if name.startswith("audit_agent/") else ELSEWHERE
                pieces = [" ".join(words[n:n + size]) for n in range(max(1, len(words) - size + 1))]
                found += [(number, piece, name) for piece in pieces if f" {piece} " in text]
        self.assertEqual(found, [])

    def test_no_name_of_the_files_stands_in_the_application(self):
        names = {*sealed_files.NAME.values(), *(p[2] for p in sealed_files.PAY), *(b[1] for b in sealed_files.BILLS), *(e[1] for e in sealed_files.LEDGER), "Zorawar",
                 *(f[1] for f in sealed_files_2.FEES), *(v[4] for v in sealed_files_2.VOUCHERS), "Nandanvan", "Tarang"}
        text = "\n".join(p.read_text(encoding="utf-8", errors="ignore").casefold() for p in (ROOT / "audit_agent").rglob("*") if p.suffix in (".py", ".json", ".md"))
        self.assertEqual([n for n in sorted(names) if n.casefold() in text], [])

    def test_every_request_has_a_file_and_an_answer(self):
        folder = Path(tempfile.mkdtemp())
        sealed_files.make(folder)
        self.assertEqual({f for _, f, _ in sealed.seals() if f != "↳"}, {p.name for p in folder.iterdir()})
        right = sealed_files.right()
        self.assertEqual(sorted(right), NUMBERS[1])
        for number, want in [*right.items(), *sealed_files_2.right().items()]:
            self.assertTrue(want["rows"], number)
        rows = list(load_workbook(folder / "far_2025_26.xlsx")["Register"].iter_rows(values_only=True))
        self.assertEqual(rows[-1][7], sum(v[3] for v in right[1]["rows"].values()))          # two ways to one total

    def test_the_second_set_has_its_files_and_answers_too(self):
        folder, right = Path(tempfile.mkdtemp()), sealed_files_2.right()
        sealed_files_2.make(folder)
        self.assertEqual({f for _, f, _ in sealed.seals(sealed.SETS[2][0]) if f != "↳"}, {p.name for p in folder.iterdir()})
        self.assertEqual(sorted(right), NUMBERS[2])
        fees = [r for r in load_workbook(folder / "fee_register_2025_26.xlsx").active.iter_rows(min_row=5, values_only=True)]
        self.assertEqual([sum(r[n] for r in fees) for n in (5, 6, 7)], [sum(v[k] for v in right[28]["rows"].values()) for k in (0, 1, 2)])
        paid = [r for r in fees if r[8]]
        self.assertEqual([len(paid), sum(r[7] for r in paid)], [sum(v[k] for v in right[30]["rows"].values()) for k in (0, 1)])
        spent = [r for r in load_workbook(folder / "site_vouchers_q4.xlsx").active.iter_rows(min_row=5, values_only=True)]
        for number in (38, 50):
            self.assertEqual([len(spent), sum(r[5] for r in spent)], [sum(v[k] for v in right[number]["rows"].values()) for k in (0, 1)], number)
        for number in (43, 46):
            self.assertEqual(sum(r[5] for r in spent), sum(map(sum, right[number]["rows"].values())), number)


class TheJudge(unittest.TestCase):
    WANT = {"rows": {"FA-1=Lathe": [500, date(2026, 1, 2)], "FA-2=Drill": [300.5, date(2026, 1, 1)]}, "order": True, "never": ["FA-3", "Press"], "look": {"header": "green", "bold_total": True}}

    def book(self, rows, fill="1E6B34", bold=True):
        wb = Workbook()
        ws = wb.active
        for row in [["Paper"], ["Asset", "Cost", "Day"], *rows, ["Total", 800.5, None]]:
            ws.append(row)
        for c in ws[2]:
            c.fill = PatternFill("solid", fgColor=fill)
        ws.cell(ws.max_row, 1).font = Font(bold=bold)
        path = Path(tempfile.mkdtemp()) / "b.xlsx"
        wb.save(path)
        return load_workbook(path)

    def test_right_partly_and_wrong_are_told_apart(self):
        good = [["Lathe", 500, date(2026, 1, 2)], ["Drill", 300.5, date(2026, 1, 1)]]
        self.assertEqual(sealed.judge(self.book(good), "", self.WANT)[0], "fully right")
        for rows, look, why in ((good[::-1], {}, "order"), ([*good, ["Press", 1, None]], {}, "not asked for"), (good[:1], {}, "Drill"), (good, {"fill": "2F75B5"}, "green"), (good, {"bold": False}, "bold")):
            verdict, said = sealed.judge(self.book(rows, **look), "", self.WANT)
            self.assertEqual(verdict, "partly right", said)
            self.assertIn(why, said)
        self.assertEqual(sealed.judge(self.book([["Lathe", 501, date(2026, 1, 2)]]), "", self.WANT)[0], "wrong")
        self.assertEqual(sealed.judge(None, "Which file do you mean?", self.WANT)[0], "wrong")

    def test_a_table_in_the_reply_counts_when_there_is_no_workbook(self):
        want = {"rows": {"Harbour": [150000, "Cr"], "Metro": [12.5, "Dr"]}, "order": False, "never": [], "look": {}}
        self.assertEqual(sealed.judge(None, "| Site | Amount | Side |\n|---|---:|---|\n| Harbour | 1,50,000.00 | Cr |\n| Metro | **12.50%** | Dr |", want)[0], "fully right")
        self.assertEqual(sealed.judge(None, "Harbour: ₹1,50,000 Cr", want)[0], "partly right")


if __name__ == "__main__":
    unittest.main()
