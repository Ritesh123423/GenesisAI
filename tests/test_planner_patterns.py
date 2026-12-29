"""The planner gets no new pattern for a single wording: the count of patterns, alternatives and listed words may only go down."""

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ci")]
import planner_patterns  # noqa: E402


class ThePlannerGetsNoNewPattern(unittest.TestCase):
    def test_the_count_does_not_go_up(self):
        most = json.loads((ROOT / "ci" / "baseline.json").read_text())["planner"]
        for name, n in planner_patterns.total().items():
            self.assertLessEqual(n, most[name], f"{name} in planner.py and rules.py went up. Look for the general cause instead of adding a pattern.")

    def test_what_is_counted(self):
        source = "import re\n_A = re.compile(r'a|b|c')\n_WORDS = {'one', 'two words'}\ndef f(x):\n    return re.search('x|y', x) or x.split('|')\n"
        self.assertEqual(planner_patterns.count(source), {"patterns": 2, "alternatives": 3, "listed_words": 3})


if __name__ == "__main__":
    unittest.main()
