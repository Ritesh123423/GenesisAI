"""When a reply may call itself completed.

Every reply of the assistant leaves through its event stream, and the stream asks ``settle`` before the last event. A reply
stays COMPLETED only when each piece of work the message asks for (``workpapers.asked``) was carried out by an engine that
says so, and nothing it checked is still wrong. Otherwise it becomes PARTIAL and begins with what is missing.

An engine that says nothing vouches for nothing: forgetting to declare work makes a reply more modest, never less.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Iterable

from audit_agent.workpapers import asked

# Tools of the free chat whose results stand on their own.
TOOL_COVERS = {"multi_pass_reconcile": ("bank_reconciliation", "unmatched"), "reconcile_datasets": ("bank_reconciliation", "unmatched")}
_CLAIMS = {"COMPLETED", "COMPLETED_WITH_WARNINGS", "PARTIAL"}

_TO_KNOW = re.compile(r"^\W*(?:(?:please|pls|can\s+you|could\s+you|hi|hello|hey)\s+)*(?:what\s+(?:is|are|does|do|was)\b|what'?s\b|explain|define|describe|meaning|"
                      r"how\s+(?:do|does|can|should|to|is|are)\b|why\b|when\s+(?:is|does|do|should|can)\b|who\s+(?:is|are|can|must|should)\b|which\s+(?:section|law|rule|standard)\b|"
                      r"is\s+it\b|tell\s+me\s+about|difference\s+between|(?:\S+\s+){1,4}kya\s+h(?:ai|ota|oti)\b|kya\s+h(?:ai|ota)\b)", re.I)
_THESE_FILES = re.compile(r"\b(?:this|these|attached|uploaded|enclosed|above|my|our|its?|is\s+(?:file|zip|folder|e-?mail|mail|bill|sheet)|is(?:me\w?|ka|ki|ke)|yeh?|client'?s?|(?:the|in|of)\s+(?:attached\s+|given\s+)?"
                          r"(?:files?|sheets?|registers?|ledgers?|statements?|listings?|workbooks?|agreements?|invoices?|documents?|trial\s+balance|tb|"
                          r"books?|returns?|exports?|data|pack|zip|folder|archive|e-?mails?|mails?|deck|slides?|presentation|ppt|pdfs?|scans?|images?|p\s*&\s*l|balance\s+sheet))\b", re.I)

# A question for facts from the data, in whatever words: "list the suppliers over 5 lakh", "who bought the most?"
_FACTS = re.compile(r"\b(?:list|show|which|who|whose|how\s+(?:many|much)|find|top|largest|highest|lowest|biggest|total|sum|count|average|dikhao|batao|nikalo|kitn[aei]|kaun\w*)\b", re.I)


@dataclass
class Work:
    """What one turn was asked to do and what its engines really did."""
    request: str = ""
    performed: dict[str, str] = field(default_factory=dict)   # piece -> how it was done
    unable: dict[str, str] = field(default_factory=dict)      # piece -> why it could not be done
    faults: list[str] = field(default_factory=list)           # checks of the result that still fail
    unvouched: str = ""                                       # why nobody can vouch for work outside the known pieces
    whole: bool = False                                       # the engine answered the whole message, part by part
    free_text: bool = False                                   # the reply is the model's own text, not the result of an engine
    known: str = ""                                           # words for what the engine did beyond the known pieces
    vouched: str = ""                                         # which engine stands behind the reply; empty means nobody does
    exempt: bool = False                                      # greetings, help, saved lessons: nothing was asked to be done
    days_held: bool = False                                   # the engine has held its rows against the days the message names ("after 31 March")

    def did(self, pieces: Iterable[str], how: str = "") -> None:
        for piece in pieces:
            self.performed.setdefault(piece, how)
            self.unable.pop(piece, None)

    def could_not(self, pieces: dict[str, str], everywhere: bool = False) -> None:
        """``everywhere``: the piece is needed on each file, so doing it on another one is not enough (three invoices, one unreadable)."""
        for piece, why in pieces.items():
            if piece not in self.performed:
                self.unable.setdefault(piece, why)
            elif everywhere:
                self.faults.append(f"{asked.label(piece)}: {why}")

    def did_all(self, how: str = "") -> None:
        """For an engine that plans the whole request and has checked each answer itself."""
        self.whole = True
        self.did(asked.keys(self.request), how)


def wants_to_know(request: str) -> bool:
    """A question about a subject ("what is section 40A(3)?"), not work to be done on the files."""
    return bool(_TO_KNOW.search(request or "")) and not _THESE_FILES.search(request or "")


def missing(work: Work) -> list[str]:
    """What the message asks for that was not done, in words, and what a check found wrong. A fault counts whatever the turn was."""
    if work.exempt:
        return list(work.faults)
    out = []
    if not wants_to_know(work.request):
        for topic in asked.parts(work.request):
            if topic.key not in work.performed:
                why = work.unable.get(topic.key, "")
                out.append(f"{topic.label}: {why}" if why else topic.label)
        if work.unvouched or work.performed and not work.whole:
            why = work.unvouched or "nothing in this reply answers it"
            clauses = asked.unrecognised(work.request, work.known)
            out += [f"“{clause}”: {why}" for clause in clauses]
            if work.unvouched and not clauses and not work.performed and not out and work.free_text and (_THESE_FILES.search(work.request) or _FACTS.search(work.request)):
                out.append(f"a check of this answer: {work.unvouched}")  # "what does this file say?"
    return out + [f for f in work.faults if f not in out]


def _from_payload(payload: dict[str, Any]) -> list[str]:
    """What an engine that ended PARTIAL recorded about the part it left out."""
    out = [str(w["message"]) for w in payload.get("warnings") or [] if w.get("message") and w.get("code") != "capability_overridden"]
    if (payload.get("context") or {}).get("answer_cut_short"):
        out.append("The answer was cut short because it reached the local model's length limit.")
    for row in (payload.get("coverage") or {}).get("documents") or []:
        if row.get("status") in ("omitted", "unreadable") and not any(str(row.get("filename")) in line for line in out):
            out.append(f"{row.get('filename')} was not reviewed" + (f": {row['detail']}" if row.get("detail") else "."))
    return list(dict.fromkeys(out))


def settle(payload: dict[str, Any], work: Work, files: bool = False) -> dict[str, Any]:
    """The last event of a turn with the status it has earned.

    ``files``: the turn has files attached. Then an engine has to stand behind the reply; a route that names none is taken to
    have passed on the model's own words, so a new route that forgets to say so ends as Partial and never as Completed."""
    if payload.get("status") not in _CLAIMS:
        return payload
    if files and not (work.exempt or work.vouched or work.whole or work.performed or work.unvouched):
        work.free_text, work.unvouched = True, "no part of the program checked it, so please compare it with the file"
    left = missing(work)
    if not left and payload["status"] != "PARTIAL":
        return payload
    content = str(payload.get("content") or "")
    shown = left or [line for line in _from_payload(payload) if line.rstrip(".") not in content]
    if shown:
        nothing = left and not work.performed and asked.keys(work.request)
        content = ("**Not done yet:**" if nothing else "**Not finished. Still missing:**") + "\n" + \
            "\n".join(f"- {line[0].upper()}{line[1:]}" for line in shown) + ("\n\n" + content if content else "")
    return {**payload, "status": "PARTIAL", "content": content, "missing": left or _from_payload(payload)}
