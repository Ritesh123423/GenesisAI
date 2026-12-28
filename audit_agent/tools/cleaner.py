"""Data cleaning and normalization tools for audit datasets."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%d/%m/%Y",  # day first, as in Indian books; "01/31/2026" still falls through to the next form
    "%m/%d/%Y",
    "%d.%m.%Y",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
    "%b %d, %Y",
    "%B %d, %Y",
    "%d %b %Y",
    "%d %B %Y",
)


def normalize_column_name(name: str) -> str:
    """Convert a column header into clean snake_case."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", name.strip().lower()).strip("_")
    return cleaned or "column"


def parse_currency_or_number(value: Any) -> float | None:
    """Parse currency strings like '$1,250.50' or '(500.00)' into floats."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)

    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a", "na", "-", "--"}:
        return None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    text = re.sub(r"[^\d.\-+]", "", text)
    if not text or text in {"-", "+", "."}:
        return None

    try:
        num = float(text)
        return -abs(num) if negative else num
    except ValueError:
        return None


SHORT_YEAR_FORMATS = ("%d-%m-%y", "%d/%m/%y", "%d.%m.%y", "%d-%b-%y", "%d/%b/%y", "%d %b %y", "%d %B %y", "%d-%b, %y")


def parse_date_iso(value: Any) -> str | None:
    """Parse common date string formats into ISO YYYY-MM-DD."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")

    text = str(value).strip()
    if not text or text.lower() in {"null", "none", "n/a", "na"}:
        return None

    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    # a time after the date ("14/03/2026 10:22:05", "2026-03-14T00:00:00"), a full stop or comma in a month's name ("14 Mar., 2026")
    bare = re.sub(r"[ T]\d{1,2}:\d{2}(?::\d{2})?(?:\.\d+)?\s*(?:[ap]m)?$", "", text, flags=re.I)
    bare = re.sub(r"\s+", " ", re.sub(r"[.,](?=\s|$)", "", bare)).strip()
    # two-digit years, day first as in Indian books: "14-03-26", "14/3/26", "14-Mar-26"
    for fmt in SHORT_YEAR_FORMATS + (DATE_FORMATS if bare != text else ()):
        try:
            return datetime.strptime(bare, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return text


def iso_date(value: Any) -> str:
    """The date as YYYY-MM-DD, or nothing when the value is not a date (``parse_date_iso`` hands such text back unchanged)."""
    found = parse_date_iso(value) or ""
    return found if re.fullmatch(r"\d{4}-\d{2}-\d{2}", found) else ""


def month_first(values: Any) -> bool:
    """Whether a column of dates is written month first ("03/31/2026"): some value can only be read so and none only the other way."""
    seen = {False: 0, True: 0}
    for value in values:
        m = re.match(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.]\d{2,4}\b", value) if isinstance(value, str) else None
        if m and (int(m.group(1)) > 12) != (int(m.group(2)) > 12):
            seen[int(m.group(2)) > 12] += 1
    return seen[True] > 0 and seen[False] == 0


def month_first_iso(value: Any) -> str:
    m = re.match(r"\s*(\d{1,2})[-/.](\d{1,2})[-/.](\d{4}|\d{2})\b", value) if isinstance(value, str) else None
    if not m:
        return iso_date(value)
    try:
        return datetime(int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0), int(m.group(1)), int(m.group(2))).strftime("%Y-%m-%d")
    except ValueError:
        return ""


def clean_dataset(
    records: list[dict[str, Any]],
    numeric_fields: list[str] | None = None,
    date_fields: list[str] | None = None,
    deduplicate: bool = True,
    drop_empty_rows: bool = True,
) -> dict[str, Any]:
    """Clean and normalize a list of tabular audit records.

    Args:
        records: List of row dictionaries.
        numeric_fields: Column names (after snake_case normalization) to parse as numbers.
        date_fields: Column names (after snake_case normalization) to parse as ISO dates.
        deduplicate: Whether to remove exact duplicate rows.
        drop_empty_rows: Whether to remove rows where every field is empty/None.

    Returns:
        Dictionary with cleaned records and a detailed data quality report.
    """
    if not records:
        return {
            "cleaned_records": [],
            "quality_report": {
                "rows_in": 0,
                "rows_out": 0,
                "empty_rows_dropped": 0,
                "exact_duplicates_removed": 0,
                "numeric_parse_failures": 0,
                "null_counts": {},
            },
        }

    num_set = {normalize_column_name(f) for f in (numeric_fields or [])}
    date_set = {normalize_column_name(f) for f in (date_fields or [])}

    # Auto-detect likely numeric/date fields if not explicitly provided
    sample_keys = [normalize_column_name(k) for k in records[0].keys()]
    if not num_set:
        num_set = {
            k for k in sample_keys
            if any(tok in k for tok in ("amount", "total", "price", "cost", "debit", "credit", "balance", "qty", "tax"))
        }
    if not date_set:
        date_set = {k for k in sample_keys if "date" in k or k.endswith("_at")}

    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    empty_dropped = 0
    dupes_removed = 0
    numeric_failures = 0
    null_counts: dict[str, int] = {k: 0 for k in sample_keys}

    for raw_row in records:
        row: dict[str, Any] = {}
        for orig_k, orig_v in raw_row.items():
            k = normalize_column_name(str(orig_k))
            v = orig_v.strip() if isinstance(orig_v, str) else orig_v
            if v == "" or (isinstance(v, str) and v.lower() in {"null", "none", "n/a"}):
                v = None

            if k in num_set and v is not None:
                parsed = parse_currency_or_number(v)
                if parsed is None:
                    numeric_failures += 1
                else:
                    v = parsed
            elif k in date_set and v is not None:
                v = parse_date_iso(v)

            row[k] = v

        if drop_empty_rows and all(val is None for val in row.values()):
            empty_dropped += 1
            continue

        if deduplicate:
            sig = repr(sorted((str(k), str(v)) for k, v in row.items()))
            if sig in seen:
                dupes_removed += 1
                continue
            seen.add(sig)

        for k, v in row.items():
            if v is None:
                null_counts[k] = null_counts.get(k, 0) + 1

        cleaned.append(row)

    return {
        "cleaned_records": cleaned,
        "quality_report": {
            "rows_in": len(records),
            "rows_out": len(cleaned),
            "empty_rows_dropped": empty_dropped,
            "exact_duplicates_removed": dupes_removed,
            "numeric_parse_failures": numeric_failures,
            "null_counts": {k: v for k, v in null_counts.items() if v > 0},
            "normalized_numeric_fields": sorted(num_set),
            "normalized_date_fields": sorted(date_set),
        },
    }
