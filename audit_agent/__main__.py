"""Allow running `python3 -m audit_agent`."""

from __future__ import annotations

import sys

from audit_agent.cli import main

if __name__ == "__main__":
    sys.exit(main())
