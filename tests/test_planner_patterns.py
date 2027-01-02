"""The planner gets no new pattern for a single wording, and neither do the readers of a message: the count of patterns, alternatives and
listed words may only go down."""

import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ci")]
import planner_patterns  # noqa: E402


class NoNewPattern(unittest.TestCase):
    def test_the_count_does_not_go_up(self):
        most = json.loads((ROOT / "ci" / "baseline.json").read_text())
        for group, files in planner_patterns.GROUPS.items():
            for name, n in planner_patterns.total(group=group).items():
                self.assertLessEqual(n, most[group][name], f"{name} in {', '.join(files)} went up. Look for the general cause instead of adding a pattern.")

    def test_what_is_counted(self):
        source = "import re\n_A = re.compile(r'a|b|c')\n_WORDS = {'one', 'two words'}\ndef f(x):\n    return re.search('x|y', x) or x.split('|')\n"
        self.assertEqual(planner_patterns.count(source), {"patterns": 2, "alternatives": 3, "listed_words": 3})

    def test_a_list_hidden_in_a_function_counts_for_the_readers(self):
        source = "def f(x):\n    return x in ('drop', 'skip', 'leave out')\n"
        self.assertEqual((planner_patterns.count(source)["listed_words"], planner_patterns.count(source, inside=True)["listed_words"]), (0, 4))

    def test_the_daily_check_fails_when_it_rises(self):
        now = {"patterns": 1, "alternatives": 1, "listed_words": 1}
        for group in planner_patterns.GROUPS:
            limits = {g: now if g != group else {**now, "listed_words": 0} for g in planner_patterns.GROUPS}
            with mock.patch.object(planner_patterns, "total", lambda *a, **k: now), mock.patch.object(planner_patterns.json, "loads", lambda text: limits), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(planner_patterns.main(), 1, group)


if __name__ == "__main__":
    unittest.main()
