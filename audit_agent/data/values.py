"""Cell values: classification, exact numeric parsing and storage encoding.

Parsing reuses the Phase A normalisers, which refuse to guess ambiguous
separators and ambiguous day/month dates.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from functools import lru_cache
from typing import Any

from audit_agent.tools.document_intelligence import _normalise_amount, _normalise_date

_NUMERIC_LIKE = re.compile(
    r"^\(?\s*[-+]?\s*(?:INR|USD|EUR|GBP|Rs\.?|NPR|₹|\$|€|£)?\s*[-+]?\d[\d,]*(?:\.\d+)?\s*\)?\s*(?:CR|DR|cr|dr)?$")
_DATE_LIKE = re.compile(
    r"^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}(?:[ T]\d{1,2}:\d{2}(?::\d{2})?)?|\d{1,2}[-/ ](?:\d{1,2}|[A-Za-z]{3,9})[-/ ]\d{2,4})$")
_EMPTY_TOKENS = frozenset({"", "null", "none", "nan", "n/a", "na", "#n/a", "-", "--"})
_ANSWERS = frozenset({"n/a", "na", "-", "--"})      # no figure and no date, but somebody wrote it there: the cell is filled
NUMERIC_KINDS = ("int", "decimal")


def _is_identifier_digits(text: str) -> bool:
    """Digit strings with leading zeros or very long runs are identifiers, not quantities."""
    bare = text.replace(",", "")
    return bare.isdigit() and ((len(bare) > 1 and bare.startswith("0")) or len(bare) >= 13)


@lru_cache(maxsize=100_000)
def _classify_text(text: str) -> tuple[str, Any]:
    stripped = text.strip()
    if stripped.casefold() in _EMPTY_TOKENS:
        return ("empty", None)
    if _NUMERIC_LIKE.match(stripped) and not _is_identifier_digits(stripped):
        amount, _, _ = _normalise_amount(stripped)
        if amount is not None:
            return ("int" if amount == amount.to_integral_value() and "." not in stripped else "decimal", amount)
    if _DATE_LIKE.match(stripped) or re.fullmatch(r"\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4}", stripped):
        parsed, _, reason = _normalise_date(stripped[:10] if re.match(r"^\d{4}[-/]\d{1,2}[-/]\d{1,2}[ T]", stripped) else stripped)
        if parsed:
            return ("date", date.fromisoformat(parsed))
        if reason and "ambiguous" in reason:
            return ("date_ambiguous", None)
    return ("text", None)


def is_blank(value: Any) -> bool:
    """Whether nothing stands in a cell. "-" and "NA" hold no figure, so ``classify`` calls them empty, but they are answers and not gaps."""
    return classify(value)[0] == "empty" and not (isinstance(value, str) and value.strip().casefold() in _ANSWERS)


def classify(value: Any) -> tuple[str, Any]:
    """Return ``(kind, parsed)``. Kinds: empty, bool, int, decimal, date, date_ambiguous, text."""
    if value is None:
        return ("empty", None)
    if isinstance(value, bool):
        return ("bool", value)
    if isinstance(value, int):
        return ("int", Decimal(value))
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            return ("empty", None)
        amount = Decimal(repr(value))
        return ("int" if value.is_integer() else "decimal", amount)
    if isinstance(value, Decimal):
        return ("int" if value == value.to_integral_value() else "decimal", value)
    if isinstance(value, datetime):
        return ("date", value.date())
    if isinstance(value, date):
        return ("date", value)
    return _classify_text(str(value))


def to_decimal(value: Any) -> Decimal | None:
    kind, parsed = classify(value)
    return parsed if kind in NUMERIC_KINDS else None


def to_date(value: Any) -> date | None:
    kind, parsed = classify(value)
    return parsed if kind == "date" else None


def encode_cell(value: Any) -> Any:
    """What is written to storage: numbers stay numbers, dates become ISO text, bytes are rejected."""
    if value is None or isinstance(value, (int, float, str)) and not isinstance(value, bool):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return None
        return value
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ") if value.time() != datetime.min.time() else value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return str(value)


def shape(value: Any) -> str:
    """A format fingerprint: digits become 9, letters A, other characters stay."""
    text = str(value).strip()
    return re.sub(r"[A-Za-z]+", "A", re.sub(r"\d+", "9", text))[:40]


def normalise_key(value: Any) -> Any:
    """Comparable form of a key value: numbers by value, dates as ISO, text trimmed and case-folded."""
    kind, parsed = classify(value)
    if kind in NUMERIC_KINDS:
        return ("n", str(parsed.normalize()) if parsed != 0 else "0")
    if kind == "date":
        return ("d", parsed.isoformat())
    if kind == "empty":
        return None
    text = re.sub(r"\s+", " ", str(value)).strip().casefold()
    bare = re.sub(r"[^0-9a-z]+", "", text)
    if bare.isdigit():
        return ("n", bare.lstrip("0") or "0")
    return ("t", bare or text)
