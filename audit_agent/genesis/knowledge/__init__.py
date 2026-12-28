"""Professional knowledge that does not depend on any model: methods shipped with GenesisAI, and what the user has approved.

``methods.json`` holds general methods. The versioned ``KnowledgeStore`` (agent/knowledge.py) holds what users add; only
APPROVED records are used, engagement-scoped ones only in their own engagement. A note may carry a jurisdiction, a
framework and the dates it is in force; notes that do not apply to the assignment are left out, not merely ranked lower.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any


@dataclass
class Note:
    title: str
    text: str
    authority: str = "method"          # method | standard | approved (added and approved by the user)
    source: str = ""
    topics: str = ""
    jurisdiction: str = ""
    framework: str = ""
    effective_from: str = ""
    effective_to: str = ""
    scope: str = "GENERAL"
    columns: list[str] = field(default_factory=list)   # of a usual layout: its columns, and which of them wait for evidence
    blank: list[str] = field(default_factory=list)
    rules: dict[str, str] = field(default_factory=dict)
    cautions: list[dict[str, str]] = field(default_factory=list)

    def shown(self) -> str:
        return f"- {self.title}{f' ({self.source})' if self.source else ''}: {self.text}"


@lru_cache(maxsize=1)
def _shipped() -> tuple[Note, ...]:
    raw = json.loads((Path(__file__).parent / "methods.json").read_text(encoding="utf-8"))
    return tuple(Note(**n) for n in raw["notes"])


@lru_cache(maxsize=1)
def _layouts() -> tuple[Note, ...]:
    raw = json.loads((Path(__file__).parent / "layouts.json").read_text(encoding="utf-8"))
    return tuple(Note(**n) for n in raw["notes"])


def _approved(store: Any, engagement_id: str | None) -> list[Note]:
    if store is None:
        return []
    out = []
    for r in store.list(status="APPROVED", engagement_id=engagement_id or "", limit=500):
        p = r.get("provenance") or {}
        out.append(Note(r["title"], r["content"][:1200], "approved", str(p.get("source") or p.get("filename") or "approved by the user"),
                        r.get("category", ""), str(p.get("jurisdiction", "")), str(p.get("framework", "")),
                        str(p.get("effective_from", "")), str(p.get("effective_to", "")), r.get("scope", "GENERAL")))
    return out


def _stem(word: str) -> str:
    return re.sub(r"(?:ies|es|s|ing|ed)$", "", word) if len(word) > 4 else word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z]{3,}", text.casefold())]


def applies(note: Note, *, jurisdiction: str = "", framework: str = "", on: dt.date | None = None) -> bool:
    """A note tied to another country, framework or time does not apply. One without such a tie applies generally."""
    if note.jurisdiction and jurisdiction and note.jurisdiction.casefold() != jurisdiction.casefold():
        return False
    if note.framework and framework and note.framework.casefold() not in framework.casefold():
        return False
    day = on.isoformat() if on else ""
    return not (day and ((note.effective_from and day < note.effective_from) or (note.effective_to and day > note.effective_to)))


def search(query: str, *, store: Any = None, engagement_id: str | None = None, jurisdiction: str = "", framework: str = "",
           on: dt.date | None = None, limit: int = 3) -> list[Note]:
    """The notes that bear on a piece of work, best first (BM25 over title, topics and text; a user's approved note counts more)."""
    notes = [n for n in [*_shipped(), *_approved(store, engagement_id)]
             if applies(n, jurisdiction=jurisdiction, framework=framework, on=on)]
    return _best(query, notes, limit)


def layout(query: str, *, store: Any = None, engagement_id: str | None = None) -> Note | None:
    """How a working paper on this subject is usually laid out; None when no subject of the list is meant."""
    found = _best(query, list(_layouts()), 1)
    return found[0] if found else None


def _best(query: str, notes: list[Note], limit: int) -> list[Note]:
    """The notes that share the most telling words with the query (BM25 over title, topics and text)."""
    docs = [_words(f"{n.title} {n.title} {n.topics} {n.topics} {n.text}") for n in notes]
    if not docs:
        return []
    average = sum(map(len, docs)) / len(docs)
    seen: dict[str, int] = {}
    for d in docs:
        for w in set(d):
            seen[w] = seen.get(w, 0) + 1
    asked = set(_words(query))
    scored = []
    for n, d in zip(notes, docs):
        score = 0.0
        for w in asked & set(d):
            f = d.count(w)
            idf = math.log(1 + (len(docs) - seen[w] + 0.5) / (seen[w] + 0.5))
            score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / average))
        if score:
            scored.append((score * (1.5 if n.authority == "approved" else 1.0), n))
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0] if scored else 0
    return [n for score, n in scored[:limit] if score >= 0.35 * best]
