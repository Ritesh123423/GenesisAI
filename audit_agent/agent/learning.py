"""Lessons the user teaches in chat. Nothing is applied until the user approves it.

Two kinds change the clause table: the columns to use, and the category of a kind of clause.
Lessons stay inside their engagement unless the user says "for all engagements", and never
leave the organisation. Everything is read from the user's own words; no model is involved.
"""

from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from audit_agent.tools import clause_register

_ALL_ENGAGEMENTS = re.compile(r"\b(?:for|in|on)\s+(?:all|every)\s+(?:engagements?|clients?|files)\b", re.I)
_STANDING = re.compile(r"\b(?:always|from now on|by default|remember|next time|going forward)\b", re.I)
_APPROVE = re.compile(r"^(?:yes\b[,\s]*)?(?:(?:approve|save|remember|confirm)(?:\s+(?:it|this|that))?)?[.!\s]*$", re.I)
_REJECT = re.compile(r"^(?:no\b[,\s]*)?(?:(?:reject|cancel|discard|do not|don'?t)(?:\s+(?:save|remember))?(?:\s+(?:it|this|that))?)?[.!\s]*$", re.I)
_LIST = re.compile(r"\bwhat\b[^?.!]{0,30}\b(?:learn(?:ed|t)|remember(?:ed)?)\b|\b(?:show|list)\b[^?.!]{0,20}\blessons?\b", re.I)
_FORGET = re.compile(r"^\s*(?:please\s+)?(?:forget|delete|remove)\s+lesson\s*#?\s*(\d+)\b", re.I)


def is_teaching(message: str) -> bool:
    """Whether a message is about what to remember: a standing instruction, or the list of lessons."""
    return bool(_STANDING.search(message) or _LIST.search(message) or _FORGET.search(message))


_CLAUSE = r"\bclause\s+(\d{1,2}(?:\.\d{1,3})*)"
_RECATEGORISE = [re.compile(p, re.I) for p in (
    rf"\b(?:categori[sz]e|classify|mark|treat)\s+{_CLAUSE}\s+(?:as|under)\s+(.+)",
    rf"{_CLAUSE}\s+(?:should be|belongs)\s+(?:in|under|to)?\s*(?:the\s+)?(?:category\s+)?(.+)",
    rf"{_CLAUSE}\s+is\s+(?:an?\s+)?(.+)")]


def signature(text: str) -> str:
    """The opening words that identify this kind of clause in other documents."""
    lead = re.split(r"[:.;,]", text.strip(), maxsplit=1)[0].split()
    words = lead[:8] if len(lead) >= 3 else text.split()[:6]
    return " ".join(words).casefold().strip(".,:;")


def _category_name(raw: str, strict: bool) -> str | None:
    """A known category for the user's word; a new name is accepted only when the wording was explicit."""
    name = re.split(r"[.,;!]|\bfor (?:all|every)\b|\bnot\b|\bcategory\b", raw.strip(), flags=re.I)[0].strip(" \"'")
    if not name or len(name) > 40:
        return None
    for known, pattern in clause_register._CATEGORIES:
        if name.casefold() == known.casefold() or re.fullmatch(rf"(?:{pattern})s?(?:\s+clause)?", name, re.I):
            return known
    return None if strict or len(name.split()) > 4 else name[0].upper() + name[1:]


class Lessons:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._run("CREATE TABLE IF NOT EXISTS lessons (id INTEGER PRIMARY KEY AUTOINCREMENT, org_id TEXT, engagement_id TEXT,"
                  " kind TEXT, data TEXT, summary TEXT, status TEXT, created_by TEXT, created_at TEXT, decided_at TEXT)")

    def _run(self, sql: str, args: tuple[Any, ...] = ()) -> tuple[list[sqlite3.Row], int]:
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.row_factory = sqlite3.Row
            cursor = db.execute(sql, args)
            return cursor.fetchall(), cursor.lastrowid or cursor.rowcount

    def visible(self, org_id: str, engagement_id: str, status: str = "APPROVED") -> list[dict[str, Any]]:
        rows, _ = self._run("SELECT * FROM lessons WHERE org_id=? AND (engagement_id=? OR engagement_id='') AND status=? ORDER BY id",
                            (org_id, engagement_id, status))
        return [{**dict(row), "data": json.loads(row["data"])} for row in rows]

    def propose(self, org_id: str, engagement_id: str, user_id: str, kind: str, data: dict[str, Any], summary: str) -> int:
        return self._run("INSERT INTO lessons (org_id, engagement_id, kind, data, summary, status, created_by, created_at)"
                         " VALUES (?,?,?,?,?,'PENDING',?,?)",
                         (org_id, engagement_id, kind, json.dumps(data), summary, user_id,
                          datetime.now(timezone.utc).isoformat()))[1]

    def decide(self, lesson_id: int, org_id: str, engagement_id: str, status: str) -> bool:
        return bool(self._run("UPDATE lessons SET status=?, decided_at=? WHERE id=? AND org_id=? AND (engagement_id=? OR engagement_id='')",
                              (status, datetime.now(timezone.utc).isoformat(), lesson_id, org_id, engagement_id))[1])

    def applied_to_tables(self, org_id: str, engagement_id: str) -> dict[str, Any]:
        """``{columns: (id, names) | None, categories: [(id, signature, category)]}``; the newest lesson wins."""
        out: dict[str, Any] = {"columns": None, "categories": []}
        # Organisation-wide first, so an engagement's own lesson overrides it.
        for lesson in sorted(self.visible(org_id, engagement_id), key=lambda row: (row["engagement_id"] != "", row["id"])):
            if lesson["kind"] == "columns":
                out["columns"] = (lesson["id"], lesson["data"]["names"])
            elif lesson["kind"] == "category":
                out["categories"].insert(0, (lesson["id"], lesson["data"]["signature"], lesson["data"]["category"]))
        return out


def handle(store: Lessons, message: str, *, org_id: str, engagement_id: str, user_id: str,
           session: dict[str, Any], documents: list[tuple[str, dict[str, Any]]]) -> str | None:
    """Answer a teaching message, or return ``None`` so the message is handled as usual.

    ``documents`` are ``(filename, extraction)`` pairs the user is working on.
    """
    text = " ".join((message or "").split())
    pending = session.pop("pending_lesson", None)  # an approval only counts straight after the proposal
    if pending and text:
        if _APPROVE.match(text):
            store.decide(pending, org_id, engagement_id, "APPROVED")
            return f"Saved as lesson #{pending}. I will apply it to clause tables from now on. Say “forget lesson {pending}” to undo it."
        if _REJECT.match(text):
            store.decide(pending, org_id, engagement_id, "REJECTED")
            return "Not saved. Nothing has changed."

    forget = _FORGET.match(text)
    if forget:
        done = store.decide(int(forget.group(1)), org_id, engagement_id, "FORGOTTEN")
        return f"Lesson #{forget.group(1)} is forgotten." if done else f"There is no lesson #{forget.group(1)} here."
    if _LIST.search(text):
        lessons = store.visible(org_id, engagement_id)
        if not lessons:
            return ("I have no approved lessons yet. You can teach me, for example: “Always use columns Clause No, Heading, "
                    "Clause Text and Remarks” or “Categorise clause 3.3 as Fees”.")
        return "**What you have taught me**\n\n" + "\n".join(
            f"- **#{row['id']}** {row['summary']} ({'all engagements' if not row['engagement_id'] else 'this engagement'})"
            for row in lessons)
    if "?" in text:
        return None

    scope = "" if _ALL_ENGAGEMENTS.search(text) else engagement_id
    where = "in all engagements" if not scope else "in this engagement"

    def proposal(kind: str, data: dict[str, Any], summary: str) -> str:
        session["pending_lesson"] = store.propose(org_id, scope, user_id, kind, data, summary)
        return f"Here is what I understood:\n\n**{summary}** ({where})\n\nReply **approve** to save it, or **reject**."

    if _STANDING.search(text):
        columns = clause_register.requested_columns(_ALL_ENGAGEMENTS.sub("", text))
        if columns:
            names = [name for name, _, _ in columns]
            return proposal("columns", {"names": names}, f"Use these columns for clause tables: {', '.join(names)}")

    for number, pattern in enumerate(_RECATEGORISE):
        match = pattern.search(text)
        if not match:
            continue
        clause_number, category = match.group(1), _category_name(match.group(2), strict=number == 2)
        if category is None:
            continue
        for filename, document in documents:
            clause = next((c for c in clause_register.clauses(document)[0] if c["number"] == clause_number and c["text"]), None)
            if clause:
                mark = signature(clause["text"])
                return proposal("category", {"signature": mark, "category": category, "learned_from": filename},
                                f"Put clauses containing “{mark}” under the category “{category}”")
        return f"I could not find clause {clause_number}. Attach or select the agreement it is in, then tell me again."
    return None
