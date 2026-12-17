"""Data cleaning and normalization tools for audit datasets."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%d-%m-%Y",
    "%m/%d/%Y",
    "%d/%m/%Y",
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
    return text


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
            sig = repr(sorted((k, str(v)) for k, v in row.items()))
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
