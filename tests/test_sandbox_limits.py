"""A program that takes too long or too much memory is stopped with everything it started, and the reason is told plainly. These programs really run."""

import os
import tempfile
import time
import unittest
from pathlib import Path

import pytest

from audit_agent.genesis import gateway, sandbox

FORK = """
import os, time
for n in range(2):
    if os.fork() == 0:
        if {leave}: os.setsid()
        open(os.path.join("output", f"child{{n}}"), "w").write(str(os.getpid()))
        time.sleep({child})
        open(os.path.join("output", f"late{{n}}"), "w").write("still here")
        os._exit(0)
time.sleep({parent})
print("done")
"""
FILL = """
import time
held = []
for n in range({steps}):
    held.append(bytearray(os.urandom(4096) * (25_000_000 // 4096)))
    time.sleep(0.004)
print("held", sum(map(len, held)))
time.sleep(1)
"""


@pytest.mark.needs("sandbox")
class Stopped(unittest.TestCase):
    def go(self, code, **limits):
        folder = Path(tempfile.mkdtemp())
        (folder / "task.py").write_text("import os\n" + code, encoding="utf-8")
        began = time.monotonic()
        ok, said = sandbox.run("task.py", folder, **limits)
        return ok, said, time.monotonic() - began, folder / "output"

    def gone(self, place, count=2):
        children = [int(p.read_text()) for p in place.glob("child*")]
        self.assertEqual(len(children), count)
        time.sleep(0.2)
        for p in children:
            with self.assertRaises(ProcessLookupError, msg=f"child {p} runs on"):
                os.kill(p, 0)
        self.assertEqual(list(place.glob("late*")), [])

    def test_a_forked_child_is_stopped_at_the_time_limit(self):
        for leave in (False, True):          # also one that left the group
            ok, said, took, place = self.go(FORK.format(leave=leave, child=60, parent=60), seconds=1.5)
            self.assertEqual((ok, said), (False, "The program ran for more than 1.5 seconds."))
            self.assertLess(took, 5)
            self.gone(place)

    def test_nothing_runs_on_after_a_program_that_ended_well(self):
        ok, said, took, place = self.go(FORK.format(leave=False, child=60, parent=0.6), seconds=20)
        self.assertEqual((ok, said.strip()), (True, "done"))
        self.assertLess(took, 5)
        self.gone(place)

    def test_memory_is_counted_over_all_processes_and_the_reason_is_told(self):
        ok, said, _, _ = self.go(FILL.format(steps=30), memory_gb=0.4)
        self.assertEqual((ok, said), (False, "The program was stopped because it took more than 0.4 GB of memory."))
        both = "for n in range(2):\n    if os.fork() == 0:\n        break\n" + FILL.format(steps=8)      # three processes, none of them above the limit
        ok, said, _, _ = self.go(both, memory_gb=0.4)
        self.assertEqual((ok, said), (False, "The program was stopped because it took more than 0.4 GB of memory."))
        ok, said, _, _ = self.go(FILL.format(steps=8), memory_gb=0.4)
        self.assertEqual((ok, said.strip()), (True, "held 199983104"))

    def test_five_gigabytes_are_stopped_at_four(self):
        if (free := gateway.free_gb()) and free < 6.5:
            self.skipTest(f"only {free:.1f} GB of memory is free, and filling it would slow the Mac down")
        ok, said, took, _ = self.go(FILL.format(steps=200))
        self.assertEqual((ok, said), (False, "The program was stopped because it took more than 4 GB of memory."))

    def test_long_output_and_errors_come_back_as_their_end(self):
        ok, said, _, _ = self.go("print('x' * 50_000_000)\nprint('the end')")
        self.assertTrue(ok and said.endswith("the end\n") and len(said) == 3000)
        ok, said, _, _ = self.go("print('before')\nraise ValueError('the reason')")
        self.assertTrue(not ok and said.strip().endswith("ValueError: the reason"))


if __name__ == "__main__":
    unittest.main()
