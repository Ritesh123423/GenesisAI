"""The names of parties, companies and people in the files of an engagement, so that none of them leaves this computer.

Only the gateway asks for them, and only when a provider outside is about to get something (``gateway.outgoing``). A column holds names when its
heading says so (party, customer, vendor, director …) or when most of its words are written like names ("Chitra Devi", "OMKAR GARDENS"). Every
file of the engagement counts, not only those of the message. What was found is kept in memory, never on the disk. A file with tables that
cannot be read stops the call: a name nobody could look up cannot be covered.
"""
from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from audit_agent.genesis.gateway import NotPermitted, companies_in

if TYPE_CHECKING:
    from audit_agent.genesis.evidence import Frame

LONGEST = 90                                               # characters of a name; what is longer is a text
_WHO = re.compile(r"\b(?:director|entity|entities)s?\b", re.I)            # beside the headings rules.py knows
_LIKE_A_NAME = re.compile(r"[^\W\d_a-z][\w.&'’-]*(?:\s+(?:&|and|of|the|[^\W\d_a-z][\w.&'’-]*))*\s+[^\W\d_a-z][\w.&'’-]*")


def in_frames(frames: Iterable[Frame]) -> list[str]:
    """Every name in some tables, and the companies their titles speak of, each once and in the order found."""
    from audit_agent.genesis import rules
    from audit_agent.workpapers.corrections import _everyday
    out: dict[str, None] = {}
    for f in frames:
        for title in f.titles:
            out |= dict.fromkeys(companies_in(title))
        for column, kind in f.kinds.items():
            if kind not in ("text", "id") or column not in f.df:
                continue
            values = [" ".join(str(v).split()) for v in f.df[column].dropna().unique()]
            values = [v for v in values if len(v) <= LONGEST and sum(c.isalpha() for c in v) > 1]
            heading = re.sub(r"[\W_]+", " ", column)
            if rules._PARTY.search(heading) or _WHO.search(heading) or values and 2 * sum(bool(_LIKE_A_NAME.fullmatch(v)) for v in values) >= len(values):
                out |= dict.fromkeys(v for v in values if v.casefold() not in _everyday())      # an account called "Cash" names nobody
    return list(out)


class OfEngagements:
    """Answers for an engagement id with every name its files hold, and the client's own."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self._read: dict[str, tuple[str, ...]] = {}        # by the content of the file

    def __call__(self, engagement_id: str) -> tuple[str, ...]:
        with self.db.connect() as db:
            files = db.execute("SELECT original_filename, stored_path, extension, sha256 FROM evidence_items WHERE engagement_id=?", (engagement_id,)).fetchall()
            client = [str(r["name"]) for r in db.execute("SELECT o.name FROM organisations o JOIN engagements e ON e.org_id=o.id WHERE e.id=?", (engagement_id,))]
        return tuple(dict.fromkeys([*client, *(name for row in files for name in self._of(row))]))

    def _of(self, row: Any) -> tuple[str, ...]:
        from audit_agent.genesis.evidence import Evidence
        from audit_agent.tools import formats, office_file
        key, suffix = str(row["sha256"]), str(row["extension"]).lower()
        if key not in self._read and suffix in formats.PROSE | formats.CONTAINERS:
            self._read[key] = ()                           # a letter has no columns
        if key not in self._read:
            folder = Path(tempfile.mkdtemp(prefix="names-"))
            try:
                office_file.copy(row["stored_path"], folder / f"file{suffix}")
                held = Evidence(folder, quick=True)
                if not held.frames and not held.inputs.sheets and suffix != ".pdf":
                    raise ValueError("no sheet could be read")
                self._read[key] = tuple(in_frames(held.frames.values()))
            except Exception as problem:
                raise NotPermitted(f"The names in “{row['original_filename']}” could not be read, so they could not be covered and nothing was sent.") from problem
            finally:
                shutil.rmtree(folder, ignore_errors=True)
        return self._read[key]
