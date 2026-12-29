"""The unseen requests stay unseen: none of them stands in the application or in its tests, and the right answers come from the files alone."""

import re
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "benchmark"), str(ROOT)]
import unseen  # noqa: E402
import unseen_files  # noqa: E402

from audit_agent.tools import parser  # noqa: E402


def _plain(text):
    return " ".join(re.findall(r"\w+", text.casefold()))


class Unseen(unittest.TestCase):
    def test_no_request_stands_in_the_code(self):
        asked = unseen.requests()
        self.assertEqual([n for n, _, _ in asked], list(range(1, 43)))
        held = _plain("\n".join(p.read_text(encoding="utf-8", errors="ignore") for folder in ("audit_agent", "tests") for p in (ROOT / folder).rglob("*") if p.suffix in (".py", ".md", ".json", ".js", ".html")))
        self.assertEqual([n for n, _, request in asked if _plain(request) in held], [])

    def test_the_files_are_made_and_every_request_has_its_right_answer(self):
        folder = Path(tempfile.mkdtemp())
        unseen_files.make(folder)
        self.assertEqual({f for _, f, _ in unseen.requests() if f != "↳"}, {p.name for p in folder.iterdir()})
        for p in folder.iterdir():
            self.assertGreater(parser.parse_tabular_file(str(p))["row_count"], 4, p.name)
        self.assertEqual(set(unseen_files.right()), set(range(1, 43)))


if __name__ == "__main__":
    unittest.main()
