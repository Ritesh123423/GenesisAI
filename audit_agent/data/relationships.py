"""Relationship discovery between datasets, and joins with previews.

Candidates are ranked by evidence (name similarity, type compatibility, value
overlap, uniqueness, nulls, coverage) and shown with those numbers. A join is
never run on a guess: the caller names the keys, sees a preview with the
cardinality and row-multiplication warnings, and confirms an expansion.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from difflib import SequenceMatcher
from itertools import islice
from typing import Any, Iterator

from audit_agent.data import transform
from audit_agent.data.profile import NAME_HINTS
from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, normalise_key

MAX_DISTINCT = 300_000          # distinct key values examined per column
MAX_CANDIDATE_COLUMNS = 12      # columns per side considered for discovery
MAX_JOIN_CELLS = 5_000_000      # right-side cells held in memory for a join
SAMPLE_ROWS = 20
JOIN_TYPES = ("inner", "left", "right", "full")


def _tokens(name: str) -> set[str]:
    return {t for t in re.split(r"[^a-z0-9]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", name).casefold()) if t}


def name_similarity(a: str, b: str) -> float:
    ta, tb = _tokens(a), _tokens(b)
    token = len(ta & tb) / len(ta | tb) if ta and tb else 0.0
    ratio = SequenceMatcher(None, re.sub(r"\W", "", a.casefold()), re.sub(r"\W", "", b.casefold())).ratio()
    return round(max(token, ratio), 3)


def _family(entry: dict[str, Any]) -> str:
    kind = entry["inferred_type"]
    return "number" if kind in {"integer", "decimal"} else "date" if kind == "date" else "text" if kind in {"text", "mixed"} else kind


def _named_identifier(name: str) -> bool:
    return bool(re.search(NAME_HINTS["identifier"], name.casefold()))


def _key_columns(profile: dict[str, Any]) -> list[dict[str, Any]]:
    """Columns that could be keys: not empty, not money measures, with some variety."""
    usable = []
    for entry in profile["columns"]:
        roles = {r["role"] for r in entry["roles"]}
        if entry["inferred_type"] in {"empty", "boolean"} or entry["distinct"] < 2 or entry["count"] == 0:
            continue
        if roles & {"amount", "measure", "quantity"} and not _named_identifier(entry["name"]):
            continue
        usable.append(entry)
    usable.sort(key=lambda e: (-("identifier" in {r["role"] for r in e["roles"]}), -e["uniqueness"]))
    return usable[:MAX_CANDIDATE_COLUMNS]


def _counters(store: DatasetStore, dataset: dict[str, Any], indexes: list[int]) -> dict[int, tuple[Counter, int, bool]]:
    counters = {i: Counter() for i in indexes}
    nulls = {i: 0 for i in indexes}
    capped = {i: False for i in indexes}
    for _, values in store.iter_rows(dataset["id"], indexes):
        for position, index in enumerate(indexes):
            key = normalise_key(values[position])
            if key is None:
                nulls[index] += 1
            elif key in counters[index] or len(counters[index]) < MAX_DISTINCT:
                counters[index][key] += 1
            else:
                capped[index] = True
    return {i: (counters[i], nulls[i], capped[i]) for i in indexes}


def cardinality(max_left: int, max_right: int) -> str:
    return f"{'one' if max_left <= 1 else 'many'}-to-{'one' if max_right <= 1 else 'many'}"


def discover(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], left_profile: dict[str, Any],
             right_profile: dict[str, Any], limit: int = 10) -> dict[str, Any]:
    lcols, rcols = _key_columns(left_profile), _key_columns(right_profile)
    lc = _counters(store, left, [c["index"] for c in lcols])
    rc = _counters(store, right, [c["index"] for c in rcols])
    found: list[dict[str, Any]] = []
    for a in lcols:
        for b in rcols:
            fa, fb = _family(a), _family(b)
            if fa != fb and not ({fa, fb} <= {"number", "text"}):
                continue
            ca, na, capa = lc[a["index"]]
            cb, nb, capb = rc[b["index"]]
            if not ca or not cb:
                continue
            shared = set(ca) & set(cb)
            overlap = len(shared) / min(len(ca), len(cb))
            if overlap == 0:
                continue
            similarity = name_similarity(a["name"], b["name"])
            left_rows = sum(ca.values()) + na
            right_rows = sum(cb.values()) + nb
            coverage_left = sum(ca[k] for k in shared) / left_rows if left_rows else 0.0
            coverage_right = sum(cb[k] for k in shared) / right_rows if right_rows else 0.0
            unique_side = max(a["uniqueness"], b["uniqueness"])
            score = 0.35 * similarity + 0.45 * overlap + 0.10 * unique_side + 0.10 * (1.0 if fa == fb else 0.5)
            # Dates repeat across unrelated records; reference-like identifiers are what link records.
            if fa == "date":
                score -= 0.25
            if _named_identifier(a["name"]) or _named_identifier(b["name"]) or "identifier" in {r["role"] for r in a["roles"]}:
                score += 0.10
            if overlap < 0.05 and similarity < 0.6:
                continue
            warnings = []
            if fa != fb:
                warnings.append("One column is numeric and the other text; values were compared by their normalised form.")
            if capa or capb:
                warnings.append(f"Only the first {MAX_DISTINCT:,} distinct values were examined for one column.")
            if overlap < 0.5:
                warnings.append("Less than half of the smaller column's distinct values appear in the other.")
            if na or nb:
                warnings.append("Blank keys never match; they stay unmatched.")
            found.append({
                "left_column": a["name"], "right_column": b["name"], "score": round(score, 3),
                "evidence": {"name_similarity": similarity, "value_overlap": round(overlap, 3),
                             "left_coverage": round(coverage_left, 3), "right_coverage": round(coverage_right, 3),
                             "left_uniqueness": a["uniqueness"], "right_uniqueness": b["uniqueness"],
                             "left_null_rows": na, "right_null_rows": nb, "type_compatible": fa == fb},
                "cardinality": cardinality(max(ca.values()), max(cb.values())),
                "confidence": "high" if score >= 0.75 and overlap >= 0.5 else "medium" if score >= 0.5 else "low",
                "warnings": warnings})
    found.sort(key=lambda c: -c["score"])
    return {"left": {"id": left["id"], "name": left["name"]}, "right": {"id": right["id"], "name": right["name"]},
            "candidates": found[:limit],
            "note": "Candidates are ranked by evidence and are suggestions. Choose the keys yourself before joining.",
            "scope": {"columns_examined_left": len(lcols), "columns_examined_right": len(rcols)}}


# ------------------------------------------------------------------------ join

def _positions(dataset: dict[str, Any], columns: list[str], side: str) -> list[int]:
    names = [c["name"] for c in dataset["columns"]]
    folded = [n.casefold() for n in names]
    out = []
    for column in columns:
        if column in names:
            out.append(names.index(column))
        elif column.casefold() in folded and folded.count(column.casefold()) == 1:
            out.append(folded.index(column.casefold()))
        else:
            raise transform.TransformError(f"The {side} dataset has no column named '{column}'. "
                                           f"Available: {', '.join(names[:30])}.")
    return out


def _check(on: Any, how: str) -> list[tuple[str, str]]:
    if how not in JOIN_TYPES:
        raise transform.TransformError(f"how must be one of {list(JOIN_TYPES)}.")
    if not isinstance(on, list) or not on:
        raise transform.TransformError("on must list at least one {left, right} key pair.")
    try:
        return [(str(p["left"]), str(p["right"])) for p in on]
    except (KeyError, TypeError) as exc:
        raise transform.TransformError("each key pair needs a left and a right column name.") from exc


def _key(values: list[Any], positions: list[int]) -> tuple[Any, ...] | None:
    key = tuple(normalise_key(values[i]) for i in positions)
    return None if any(k is None for k in key) else key


def _stats(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], lpos: list[int], rpos: list[int]):
    lcount: Counter = Counter()
    rcount: Counter = Counter()
    lnull = rnull = 0
    for _, values in store.iter_rows(left["id"], lpos):
        key = _key(values, list(range(len(lpos))))
        if key is None:
            lnull += 1
        else:
            lcount[key] += 1
    for _, values in store.iter_rows(right["id"], rpos):
        key = _key(values, list(range(len(rpos))))
        if key is None:
            rnull += 1
        else:
            rcount[key] += 1
    return lcount, rcount, lnull, rnull


def preview(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], on: Any, how: str = "inner") -> dict[str, Any]:
    pairs = _check(on, how)
    lpos = _positions(left, [p[0] for p in pairs], "left")
    rpos = _positions(right, [p[1] for p in pairs], "right")
    lcount, rcount, lnull, rnull = _stats(store, left, right, lpos, rpos)
    matched_keys = set(lcount) & set(rcount)
    inner = sum(lcount[k] * rcount[k] for k in matched_keys)
    left_only = sum(c for k, c in lcount.items() if k not in rcount) + lnull
    right_only = sum(c for k, c in rcount.items() if k not in lcount) + rnull
    output = {"inner": inner, "left": inner + left_only, "right": inner + right_only,
              "full": inner + left_only + right_only}[how]
    left_dup = sum(1 for c in lcount.values() if c > 1)
    right_dup = sum(1 for c in rcount.values() if c > 1)
    warnings: list[dict[str, str]] = []
    base = max(left["row_count"], right["row_count"])
    if output > base:
        warnings.append({"code": "row_multiplication", "message":
                         f"The join would produce {output:,} rows from {left['row_count']:,} and {right['row_count']:,}. "
                         "Repeated keys on both sides multiply rows; totals taken after the join could be overstated. "
                         "Consider aggregating one side by the key first."})
    if left_dup and right_dup:
        warnings.append({"code": "many_to_many", "message": "Keys repeat on both sides (many-to-many)."})
    if lnull or rnull:
        warnings.append({"code": "blank_keys", "message": f"{lnull + rnull:,} rows have a blank key and never match."})
    if not matched_keys:
        warnings.append({"code": "no_matches", "message": "No key values match. Check the columns and their formats."})
    cells = right["row_count"] * right["column_count"]
    if cells > MAX_JOIN_CELLS:
        warnings.append({"code": "right_side_too_large", "message":
                         f"The right dataset has {cells:,} cells; joins hold the right side in memory and allow {MAX_JOIN_CELLS:,}. "
                         "Filter or aggregate it first, or swap the sides."})
    sample = []
    if not any(w["code"] == "right_side_too_large" for w in warnings):
        sample = [{"row": n, "values": v} for n, v, _ in islice(_join_rows(store, left, right, lpos, rpos, how), SAMPLE_ROWS)]
    columns = _output_columns(left, right)
    return {"how": how, "on": [{"left": a, "right": b} for a, b in pairs],
            "cardinality": cardinality(max(lcount.values(), default=0), max(rcount.values(), default=0)),
            "counts": {"left_rows": left["row_count"], "right_rows": right["row_count"], "matched_keys": len(matched_keys),
                       "left_rows_matched": sum(c for k, c in lcount.items() if k in rcount),
                       "left_rows_unmatched": left_only, "right_rows_unmatched": right_only,
                       "duplicate_keys_left": left_dup, "duplicate_keys_right": right_dup, "output_rows": output},
            "columns": columns, "sample": sample, "warnings": warnings,
            "requires_confirmation": output > base,
            "note": "Keys are compared after trimming, case-folding and removing leading zeros from numeric-looking text."}


def _output_columns(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    taken = {c["name"].casefold() for c in left["columns"]}
    out = [c["name"] for c in left["columns"]]
    for column in right["columns"]:
        name = column["name"]
        if name.casefold() in taken:
            name = f"{name}_right"
        taken.add(name.casefold())
        out.append(name)
    return out


def _join_rows(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], lpos: list[int], rpos: list[int],
               how: str) -> Iterator[tuple[int, list[Any], str]]:
    index: dict[tuple[Any, ...], list[tuple[int, list[Any]]]] = {}
    for number, values in store.iter_rows(right["id"]):
        key = _key(values, rpos)
        if key is not None:
            index.setdefault(key, []).append((number, values))
    right_width = len(right["columns"])
    left_width = len(left["columns"])
    used: set[tuple[Any, ...]] = set()
    count = 0
    for number, values in store.iter_rows(left["id"]):
        key = _key(values, lpos)
        hits = index.get(key) if key is not None else None
        if hits:
            used.add(key)
            for r_number, r_values in hits:
                count += 1
                yield count, values + r_values, f"L{number}|R{r_number}"
        elif how in {"left", "full"}:
            count += 1
            yield count, values + [None] * right_width, f"L{number}|-"
    if how in {"right", "full"}:
        for key, hits in index.items():
            if key not in used:
                for r_number, r_values in hits:
                    count += 1
                    yield count, [None] * left_width + r_values, f"-|R{r_number}"
        for number, values in store.iter_rows(right["id"]):
            if _key(values, rpos) is None:
                count += 1
                yield count, [None] * left_width + values, f"-|R{number}"


def execute(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], on: Any, how: str = "inner", *,
            engagement_id: str, org_id: str, user_id: str | None, name: str | None = None,
            confirm_expansion: bool = False) -> dict[str, Any]:
    plan = preview(store, left, right, on, how)
    blocking = [w for w in plan["warnings"] if w["code"] == "right_side_too_large"]
    if blocking:
        raise transform.TransformError(blocking[0]["message"])
    if plan["requires_confirmation"] and not confirm_expansion:
        raise transform.TransformError(
            "This join would multiply rows. Re-run with confirm_expansion=true after reviewing the preview, "
            "or aggregate one side by the key first. " + plan["warnings"][0]["message"])
    pairs = _check(on, how)
    lpos = _positions(left, [p[0] for p in pairs], "left")
    rpos = _positions(right, [p[1] for p in pairs], "right")
    started = time.monotonic()
    columns = plan["columns"]
    if plan["counts"]["output_rows"] > transform.MAX_OUTPUT_ROWS:
        raise transform.TransformError(f"The result would exceed {transform.MAX_OUTPUT_ROWS:,} rows.")
    parents = [left["id"], right["id"]]
    lineage = [e for d in (left, right) for e in (d.get("lineage") or [])]
    spec = {"how": how, "on": plan["on"]}
    lineage.append({"operation": "join", "inputs": parents, **spec})
    dataset_id = store.create(engagement_id=engagement_id, org_id=org_id, kind="derived",
                              name=name or f"{left['name']} + {right['name']}", columns=columns, created_by=user_id,
                              parent_ids=parents, version=1 + max(left["version"], right["version"]), lineage=lineage)
    written = store.append(dataset_id, len(columns), _join_rows(store, left, right, lpos, rpos, how))
    operation_id = store.record(engagement_id=engagement_id, kind="join", inputs=parents, outputs=[dataset_id], spec=spec,
                                summary={"counts": plan["counts"], "cardinality": plan["cardinality"]}, status="COMPLETED",
                                warnings=plan["warnings"], created_by=user_id,
                                duration_ms=int((time.monotonic() - started) * 1000))
    store.finish(dataset_id, written, "READY", [{"index": i, "name": n} for i, n in enumerate(columns)],
                 {"operation_id": operation_id, "scope": {"rows_loaded": written, "complete": True},
                  "warnings": plan["warnings"], "derived_from": parents})
    return {"dataset": store.get(dataset_id), "operation_id": operation_id, "preview": {k: plan[k] for k in ("counts", "cardinality", "warnings")}}
