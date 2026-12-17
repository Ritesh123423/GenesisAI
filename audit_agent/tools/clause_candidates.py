"""Contract clause candidates added to a ``DocumentReadResult`` v1.0 dictionary.

These are located quotations for a reviewer, not verified facts: every
candidate is marked for review. Field names start with ``clause_`` so they are
never mistaken for the financial field candidates the extractor produces.
"""

from __future__ import annotations

import re
from typing import Any

from audit_agent.agent import retrieval

PREFIX = "clause_"
_DATE = (r"\b(?:\d{1,2}(?:st|nd|rd|th)?\s+(?:January|February|March|April|May|June|July|August|September|October|"
         r"November|December)\s+\d{4}|(?:January|February|March|April|May|June|July|August|September|October|"
         r"November|December)\s+\d{1,2},?\s+\d{4}|\d{4}-\d{2}-\d{2}|\d{1,2}[/-]\d{1,2}[/-]\d{4})\b")
_MONEY = r"(?:INR|NPR|USD|EUR|GBP|Rs\.?|₹|\$|€|£)\s?\d[\d,]*(?:\.\d+)?"
_PERIOD = r"\b(?:\d+|one|two|three|four|five|six|seven|nine|ten|twelve|thirty|sixty|ninety)[\s()-]*(?:\(\d+\)\s*)?(?:days?|months?|years?)\b"
_PARTIES = r"\bbetween\s+(.{3,160}?)\s+and\s+(.{3,160}?)(?:\.|,\s+(?:dated|on)\b|$)"
_VALUE_PATTERNS = {"effective_date": _DATE, "fee": _MONEY, "duration": _PERIOD, "payment_terms": _PERIOD,
                   "confidentiality": _PERIOD, "termination": _PERIOD}


def clause_value(key: str, text: str) -> Any:
    """The names, date, amount or period a clause states, if one matches."""
    if key == "parties":
        match = re.search(_PARTIES, text, re.I)
        return [part.strip(" ,;") for part in match.groups()] if match else None
    pattern = _VALUE_PATTERNS.get(key)
    match = re.search(pattern, text, re.I) if pattern else None
    return match.group(0) if match else None


def enrich(document: dict[str, Any]) -> dict[str, Any]:
    """Return ``document`` with clause candidates appended (contracts only, idempotent)."""
    metadata = document.get("metadata") or {}
    if retrieval.document_kind(str(metadata.get("document_type") or "")) != "contract":
        return document
    candidates = [c for c in document.get("field_candidates") or []
                  if not str(c.get("field_name") or "").startswith(PREFIX)]
    passages = retrieval.passages_from(document)
    for key in retrieval.CONTRACT_ITEMS:
        item = retrieval.ITEMS[key]
        order = retrieval.rank(passages, item, "")
        if not order:
            continue
        passage = passages[order[0]]
        value = clause_value(key, passage.text)
        transformation = ("clause quoted verbatim" if value is None else "names following 'between ... and'"
                          if key == "parties" else "first matching value in the clause")
        location = passage.location()
        candidates.append({
            "field_name": PREFIX + key, "raw_value": passage.text[:500], "normalized_value": value,
            "transformation": transformation, "confidence": 0.5 if value else 0.35, "review_required": True,
            "review_reason": "Clause located by wording; confirm against the document.",
            "source_location": {"kind": "passage", "page": location["page"], "sheet": location["sheet"],
                                "row": location["row"], "column": None, "cell": None,
                                "paragraph": location["paragraph"], "section": location["section"]},
        })
    return {**document, "field_candidates": candidates}
