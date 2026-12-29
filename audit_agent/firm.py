"""The firm whose name stands at the top of the working papers.

It is a setting of the computer the program runs on, not a part of the program: the file firm.json in the project folder, which git
leaves out (firm.example.json shows its form). Without it a neutral name is used."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

NEUTRAL = ("Audit firm", "Chartered Accountants")
_log = logging.getLogger(__name__)


def file() -> Path:
    return Path(os.environ.get("GENESIS_FIRM_FILE") or Path(__file__).resolve().parents[1] / "firm.json")


def heading() -> tuple[str, str]:
    """The two lines above the client's name: the name of the firm and what it is. Read each time, so a change needs no restart."""
    try:
        said = json.loads(file().read_text(encoding="utf-8"))
        name, what = (" ".join(str(said.get(key) or "").split())[:120] for key in ("name", "what_it_is"))
    except FileNotFoundError:
        return NEUTRAL
    except (OSError, ValueError, AttributeError) as problem:
        _log.warning("%s cannot be read, so the working papers carry a neutral name: %s", file().name, problem)
        return NEUTRAL
    return name or NEUTRAL[0], what or NEUTRAL[1]
