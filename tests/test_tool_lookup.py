"""OCR tools linked into the virtualenv are found even when it is not activated."""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audit_agent.tools.pdf_reader import _which


class ToolLookupTests(unittest.TestCase):
    def test_tool_beside_the_environment_is_found_without_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            tool = Path(tmp) / "bin" / "tesseract"
            tool.parent.mkdir()
            tool.write_text("#!/bin/sh\n")
            tool.chmod(0o755)
            with mock.patch.object(sys, "prefix", tmp), mock.patch.dict(os.environ, {"PATH": ""}):
                self.assertEqual(Path(_which("tesseract")), tool.resolve())
                self.assertIsNone(_which("no-such-tool"))


if __name__ == "__main__":
    unittest.main()
