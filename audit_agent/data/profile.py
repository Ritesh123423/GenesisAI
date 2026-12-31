"""Deterministic profiling in one streaming pass.

Sums are exact (Decimal). Order statistics use floats. Nothing is sampled for
the counts, so a profile describes every loaded row.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any

from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, is_blank, normalise_key, shape

PROFILE_VERSION = "1"
DISTINCT_CAP = 50_000
EXAMPLES = 5
SMALL_SAMPLE = 30

NAME_HINTS = {
    "identifier": r"(?:^|_)(?:id|no|num|number|code|ref|reference|voucher|invoice|sku|account|acct|utr|txn)(?:$|_)|"
                  r"\b(?:id|no|number|code|ref)\b",
    "date": r"date|day|month|period|time|dob|created|posted|due|valid",
    "amount": r"amount|amt|value|total|sum|price|rate|revenue|sales|turnover|income|cost|expense|expenditure|spend|"
              r"debit|credit|balance|fee|charge|tax|gst|vat|budget|actual|salary|pay",
    "quantity": r"qty|quantity|units|count|pieces|pcs|volume|weight",
}
SENSITIVE_NAMES = {
    "government_id": r"pan|aadhaar|aadhar|ssn|passport|tax_?id|gstin|voter",
    "contact": r"email|e-?mail|phone|mobile|contact|address",
    "financial_account": r"account_?(?:no|number)|iban|ifsc|card|cvv|swift",
    "credential": r"password|passwd|secret|token|api_?key",
    "personal": r"dob|birth|salary|wage|gender|religion|caste",
}
SENSITIVE_VALUES = {
    "email address": re.compile(r"^[\w.+-]+@[\w-]+(?:\.[\w-]+)+$"),
    "PAN-style tax ID": re.compile(r"^[A-Z]{5}\d{4}[A-Z]$"),
    "GSTIN-style tax ID": re.compile(r"^\d{2}[A-Z]{5}\d{4}[A-Z]\d[Z][A-Z0-9]$"),
    "IFSC-style bank code": re.compile(r"^[A-Z]{4}0[A-Z0-9]{6}$"),
    "12-digit ID number": re.compile(r"^\d{4}\s?\d{4}\s?\d{4}$"),
    "10-digit phone number": re.compile(r"^(?:\+?91[- ]?)?[6-9]\d{9}$"),
}

QUALITY_FORMULA = (
    "score = 100 x (0.40 x completeness + 0.30 x validity + 0.20 x uniqueness + 0.10 x consistency); "
    "completeness = filled cells / all cells in non-empty columns; validity = values that match their column's "
    "inferred type / non-empty values in typed columns; uniqueness = 1 - duplicate rows / rows; "
    "consistency = 1 - columns with a format, case or whitespace problem / columns.")
QUALITY_LIMITATIONS = [
    "The weights are a judgement, not a standard; compare scores of similar datasets, not as absolute grades.",
    "Types are inferred from the values, so a column that is mostly wrong is judged against its majority type.",
    "A low score says the data needs attention; it does not say which records are wrong.",
]


def _hint(name: str, kind: str) -> bool:
    return bool(re.search(NAME_HINTS[kind], re.sub(r"([a-z])([A-Z])", r"\1_\2", name).casefold()))


class _Column:
    __slots__ = ("kinds", "values", "numbers", "dates", "years", "months", "shapes", "lead", "trail", "double",
                 "case_groups", "max_len", "capped", "first_rows", "decimal_sum", "ambiguous", "leading_zero",
                 "sensitive_hits", "sensitive_seen", "said")

    def __init__(self) -> None:
        self.kinds: Counter[str] = Counter()
        self.said: Counter[str] = Counter()
        self.values: Counter[Any] = Counter()
        self.numbers: list[tuple[float, int]] = []
        self.dates: list[date] = []
        self.years: Counter[int] = Counter()
        self.months: Counter[str] = Counter()
        self.shapes: Counter[str] = Counter()
        self.lead = self.trail = self.double = self.max_len = 0
        self.case_groups: dict[str, set[str]] = defaultdict(set)
        self.capped = False
        self.first_rows: dict[str, int] = {}
        self.decimal_sum = Decimal(0)
        self.ambiguous = self.leading_zero = 0
        self.sensitive_hits: Counter[str] = Counter()
        self.sensitive_seen = 0


def _quantile(sorted_values: list[float], fraction: float) -> float:
    position = (len(sorted_values) - 1) * fraction
    low, high = int(math.floor(position)), int(math.ceil(position))
    return sorted_values[low] + (sorted_values[high] - sorted_values[low]) * (position - low)


def numeric_summary(column: _Column, today: date) -> dict[str, Any]:
    pairs = column.numbers
    values = [v for v, _ in pairs]
    ordered = sorted(values)
    n = len(values)
    mean = statistics.fmean(values) if n else None
    stdev = statistics.stdev(values) if n > 1 else 0.0
    out: dict[str, Any] = {
        "count": n, "sum": str(column.decimal_sum), "min": min(values) if n else None, "max": max(values) if n else None,
        "mean": mean, "median": statistics.median(values) if n else None, "stdev": stdev,
        "zero_count": sum(v == 0 for v in values), "negative_count": sum(v < 0 for v in values),
    }
    notes: list[str] = []
    outliers: list[dict[str, Any]] = []
    if n < SMALL_SAMPLE:
        notes.append(f"Only {n} values: outlier tests were not applied because they are unreliable on so few values.")
    else:
        q1, q3 = _quantile(ordered, 0.25), _quantile(ordered, 0.75)
        iqr = q3 - q1
        low, high = q1 - 1.5 * iqr, q3 + 1.5 * iqr
        median = out["median"]
        mad = statistics.median(abs(v - median) for v in values)
        skew = (sum((v - mean) ** 3 for v in values) / n) / (stdev ** 3) if stdev else 0.0
        out["skewness"] = skew
        if abs(skew) > 2:
            notes.append("The distribution is strongly skewed, so values beyond the fences can be ordinary large "
                         "values rather than errors.")
        flagged = [(v, row) for v, row in pairs if (iqr and (v < low or v > high)) or (mad and 0.6745 * abs(v - median) / mad > 3.5)]
        out["outlier_candidates"] = len(flagged)
        out["outlier_method"] = {"iqr_fences": [low, high], "modified_z_threshold": 3.5, "mad": mad}
        outliers = [{"row": row, "value": v} for v, row in sorted(flagged, key=lambda p: -abs(p[0] - median))[:EXAMPLES]]
    out["outlier_examples"] = outliers
    out["reliability_notes"] = notes
    return out


def _similar_groups(values: list[str]) -> list[list[str]]:
    """Spelling variants of the same category: equal after removing case, spaces and punctuation, or near-identical."""
    groups: dict[str, list[str]] = defaultdict(list)
    for value in values:
        groups[re.sub(r"[^0-9a-z]+", "", value.casefold())].append(value)
    found = [sorted(g) for g in groups.values() if len(g) > 1]
    keys = [k for k, g in groups.items() if len(g) == 1 and len(k) >= 4]
    if len(keys) <= 300:
        for i, a in enumerate(keys):
            for b in keys[i + 1:]:
                if abs(len(a) - len(b)) <= 2 and a[0] == b[0] and SequenceMatcher(None, a, b).ratio() >= 0.9:
                    found.append(sorted([groups[a][0], groups[b][0]]))
    return found[:20]


def profile_dataset(store: DatasetStore, dataset: dict[str, Any], today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    names = [c["name"] for c in dataset["columns"]]
    cols = [_Column() for _ in names]
    rows = 0
    row_hashes: Counter[int] = Counter()
    first_by_hash: dict[int, int] = {}
    seen_rows: list[int] = []
    for number, values in store.iter_rows(dataset["id"]):
        rows += 1
        fingerprint = hash(tuple(values))
        row_hashes[fingerprint] += 1
        first_by_hash.setdefault(fingerprint, number)
        for index, value in enumerate(values):
            c = cols[index]
            kind, parsed = classify(value)
            c.kinds[kind] += 1
            if kind == "empty":
                if not is_blank(value):                      # "-" or "NA": filled in, though with no figure
                    c.said[str(value).strip()] += 1
                    c.first_rows.setdefault(str(value).strip(), number)
                continue
            if isinstance(value, str):
                if value != value.lstrip() or value != value.rstrip():
                    c.lead += 1
                if "  " in value.strip():
                    c.double += 1
                c.max_len = max(c.max_len, len(value))
                if value.strip().isdigit() and value.strip().startswith("0") and len(value.strip()) > 1:
                    c.leading_zero += 1
            if kind in NUMERIC_KINDS:
                c.numbers.append((float(parsed), number))
                c.decimal_sum += parsed
            elif kind == "date":
                c.dates.append(parsed)
                c.years[parsed.year] += 1
                c.months[parsed.strftime("%Y-%m")] += 1
            elif kind == "date_ambiguous":
                c.ambiguous += 1
            key = value if not isinstance(value, float) else repr(value)
            if key in c.values or len(c.values) < DISTINCT_CAP:
                c.values[key] += 1
                c.first_rows.setdefault(str(key), number)
            else:
                c.capped = True
            if isinstance(value, str):
                text = value.strip()
                if len(c.shapes) < 200 or shape(text) in c.shapes:
                    c.shapes[shape(text)] += 1
                if c.sensitive_seen < 200:
                    c.sensitive_seen += 1
                    for label, pattern in SENSITIVE_VALUES.items():
                        if pattern.match(text):
                            c.sensitive_hits[label] += 1

    duplicate_rows = sum(count - 1 for count in row_hashes.values() if count > 1)
    duplicate_examples = [first_by_hash[h] for h, count in row_hashes.items() if count > 1][:EXAMPLES]
    columns_out: list[dict[str, Any]] = []
    meta: list[dict[str, Any]] = []
    total_cells = filled = typed_values = valid_values = problem_columns = 0
    for index, (name, c) in enumerate(zip(names, cols)):
        non_empty = rows - c.kinds["empty"]
        kinds = {k: v for k, v in c.kinds.items() if k != "empty" and v}
        numeric = sum(c.kinds[k] for k in NUMERIC_KINDS)
        dates = c.kinds["date"] + c.kinds["date_ambiguous"]
        flags: list[str] = []
        if not non_empty:
            inferred = "empty"
        elif numeric >= 0.9 * non_empty:
            inferred = "integer" if c.kinds["decimal"] == 0 else "decimal"
        elif dates >= 0.9 * non_empty:
            inferred = "date"
        elif c.kinds["bool"] >= 0.9 * non_empty:
            inferred = "boolean"
        elif max(kinds.values(), default=0) >= 0.9 * non_empty or (kinds.get("text", 0) >= 0.5 * non_empty):
            inferred = "text"
        else:
            inferred = "mixed"
        said = sum(c.said.values())
        missing = rows - non_empty - said
        if said and inferred in {"empty", "text", "mixed"}:  # in a column of words a dash is one of the words
            inferred, non_empty = "text" if inferred == "empty" else inferred, non_empty + said
            c.values.update(c.said)
        distinct = len(c.values)
        uniqueness = distinct / non_empty if non_empty else 0.0
        roles: list[dict[str, str]] = []
        if inferred in {"integer", "decimal"} and _hint(name, "amount"):
            roles.append({"role": "amount", "basis": "numeric values and a name that suggests money"})
        if inferred in {"integer", "decimal"} and _hint(name, "quantity"):
            roles.append({"role": "quantity", "basis": "numeric values and a name that suggests a count"})
        if inferred == "date" or (_hint(name, "date") and dates >= 0.5 * max(1, non_empty)):
            roles.append({"role": "date", "basis": "date values" if inferred == "date" else "name and some dates"})
        if (_hint(name, "identifier") and uniqueness >= 0.5) or (uniqueness >= 0.98 and non_empty >= 10 and inferred in {"text", "integer"}):
            roles.append({"role": "identifier", "basis": f"{uniqueness:.0%} of values are distinct"})
        if inferred == "text" and non_empty and distinct <= max(12, int(0.05 * non_empty)) and distinct <= 200:
            roles.append({"role": "category", "basis": f"only {distinct} distinct values"})
        if inferred in {"integer", "decimal"} and not any(r["role"] in {"amount", "quantity"} for r in roles):
            roles.append({"role": "measure", "basis": "numeric values"})

        entry: dict[str, Any] = {
            "index": index, "name": name, "inferred_type": inferred, "roles": roles, "count": non_empty,
            "missing": missing, "missing_pct": round(100 * missing / rows, 2) if rows else 0.0,
            "distinct": distinct, "distinct_is_lower_bound": c.capped, "uniqueness": round(uniqueness, 4),
            "kinds": kinds,
        }
        if inferred in {"integer", "decimal"}:
            entry["numeric"] = numeric_summary(c, today)
            invalid = non_empty - numeric
            entry["invalid_count"] = invalid
            typed_values += non_empty
            valid_values += numeric
        elif inferred == "date":
            invalid = non_empty - c.kinds["date"]
            ordered = sorted(c.dates)
            entry["date"] = {
                "min": ordered[0].isoformat() if ordered else None, "max": ordered[-1].isoformat() if ordered else None,
                "invalid_count": c.kinds["text"], "ambiguous_order_count": c.ambiguous, "missing_count": missing,
                "by_year": dict(sorted(c.years.items())), "by_month": dict(sorted(c.months.items())[-36:]),
                "future_dates": sum(d > today for d in c.dates),
                "implausible_dates": sum(d.year < 1900 or d.year > today.year + 50 for d in c.dates),
            }
            entry["invalid_count"] = invalid
            typed_values += non_empty
            valid_values += c.kinds["date"]
        elif inferred in {"text", "mixed", "boolean"}:
            top = c.values.most_common(10)
            variants = _similar_groups([str(v) for v in c.values if isinstance(v, str)]) if distinct <= 2000 else []
            entry["text"] = {
                "top_values": [{"value": v, "count": n, "first_row": c.first_rows.get(str(v))} for v, n in top],
                "max_length": c.max_len, "leading_or_trailing_space": c.lead, "double_spaces": c.double,
                "case_or_spelling_variants": variants,
            }
            if inferred == "mixed":
                typed_values += non_empty
                valid_values += max(kinds.values(), default=0)
        if c.shapes and inferred in {"integer", "decimal", "date"} and len(c.shapes) > 1:
            dominant = c.shapes.most_common(2)
            if dominant[1][1] >= 0.05 * sum(c.shapes.values()):
                flags.append("inconsistent_format")
        if c.lead or c.double:
            flags.append("whitespace")
        if entry.get("text", {}).get("case_or_spelling_variants"):
            flags.append("spelling_variants")
        if c.leading_zero:
            flags.append("leading_zeros_kept")
        if c.ambiguous:
            flags.append("ambiguous_dates")
        if inferred == "mixed":
            flags.append("mixed_types")
        entry["flags"] = flags
        problem_columns += bool(set(flags) - {"leading_zeros_kept"})
        sensitive = [{"kind": kind, "basis": "column name"} for kind, pattern in SENSITIVE_NAMES.items()
                     if re.search(pattern, name.casefold())]
        sensitive += [{"kind": label, "basis": f"{count} of the first {c.sensitive_seen} text values match this pattern"}
                      for label, count in c.sensitive_hits.items() if count >= max(3, c.sensitive_seen // 5)]
        if sensitive:
            entry["potentially_sensitive"] = sensitive
        columns_out.append(entry)
        meta.append({"index": index, "name": name, "original_name": dataset["columns"][index].get("original_name"),
                     "type": inferred, "roles": [r["role"] for r in roles], "distinct": distinct, "missing": missing,
                     "flags": flags})
        if inferred != "empty":
            total_cells += rows
            filled += non_empty

    # Candidate keys: single columns, then pairs among low-missing columns.
    candidates: list[dict[str, Any]] = []
    for entry in columns_out:
        if entry["count"] == rows and entry["uniqueness"] == 1.0 and not entry["distinct_is_lower_bound"] and rows > 1:
            candidates.append({"columns": [entry["name"]], "unique": True})
    if not candidates and 1 < rows <= 200_000:
        usable = [e for e in columns_out if e["missing"] == 0 and 2 <= e["distinct"] <= rows and e["inferred_type"] != "empty"][:12]
        for i, a in enumerate(usable):
            for b in usable[i + 1:]:
                seen: set[tuple[Any, Any]] = set()
                unique = True
                for _, values in store.iter_rows(dataset["id"], [a["index"], b["index"]]):
                    key = (normalise_key(values[0]), normalise_key(values[1]))
                    if key in seen:
                        unique = False
                        break
                    seen.add(key)
                if unique:
                    candidates.append({"columns": [a["name"], b["name"]], "unique": True})
                    break
            if candidates:
                break

    completeness = filled / total_cells if total_cells else 0.0
    validity = valid_values / typed_values if typed_values else 1.0
    uniqueness = 1 - duplicate_rows / rows if rows else 1.0
    consistency = 1 - problem_columns / len(names) if names else 1.0
    score = 100 * (0.40 * completeness + 0.30 * validity + 0.20 * uniqueness + 0.10 * consistency)
    return {
        "version": PROFILE_VERSION, "dataset_id": dataset["id"], "rows": rows, "columns": columns_out,
        "dataset": {
            "rows": rows, "column_count": len(names), "empty_columns": [c["name"] for c in columns_out if c["inferred_type"] == "empty"],
            "duplicate_rows": duplicate_rows, "duplicate_row_examples": duplicate_examples,
            "candidate_keys": candidates, "completeness": round(completeness, 4),
            "duplicate_column_names": [w for w in (dataset.get("meta") or {}).get("warnings", []) if w.get("code") == "duplicate_headers"],
            "quality": {"score": round(score, 1), "components": {
                "completeness": round(completeness, 4), "validity": round(validity, 4),
                "uniqueness": round(uniqueness, 4), "consistency": round(consistency, 4)},
                "weights": {"completeness": 0.40, "validity": 0.30, "uniqueness": 0.20, "consistency": 0.10},
                "formula": QUALITY_FORMULA, "limitations": QUALITY_LIMITATIONS},
        },
        "scope": (dataset.get("meta") or {}).get("scope"),
        "warnings": (dataset.get("meta") or {}).get("warnings", []),
    }, meta

