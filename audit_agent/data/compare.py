"""Dataset comparison: schema, totals, and record-level matching.

Records are matched on named key columns (composite keys allowed). Every match
carries its category, method and score:

  exact             key text identical on both sides
  normalised        identical after trimming, case-folding, removing leading zeros
  fuzzy_candidate   similar but not identical; NEVER confirmed automatically
  ambiguous         more than one possible partner (repeated key, or close tie)
  unmatched_left    only in the left dataset (removed)
  unmatched_right   only in the right dataset (added)

A match also lists field differences between the two rows.
"""

from __future__ import annotations

import re
import time
from collections import defaultdict
from decimal import Decimal
from difflib import SequenceMatcher
from typing import Any, Iterator

from audit_agent.data import transform
from audit_agent.data.relationships import MAX_JOIN_CELLS, name_similarity
from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, normalise_key

FUZZY_MAX_UNMATCHED = 3000
FUZZY_DEFAULT = 0.88
TIE_MARGIN = 0.03
DIFF_LIMIT = 50


def schema_diff(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    lnames = [c["name"] for c in left["columns"]]
    rnames = [c["name"] for c in right["columns"]]
    lmap = {n.casefold().strip(): n for n in lnames}
    rmap = {n.casefold().strip(): n for n in rnames}
    common = [lmap[k] for k in lmap if k in rmap]
    removed = [lmap[k] for k in lmap if k not in rmap]
    added = [rmap[k] for k in rmap if k not in lmap]
    renamed = []
    for r in list(removed):
        best = max(((name_similarity(r, a), a) for a in added), default=(0.0, None))
        if best[1] and best[0] >= 0.7:
            renamed.append({"left": r, "right": best[1], "similarity": best[0], "status": "candidate"})
    return {"common_columns": common, "only_in_left": removed, "only_in_right": added,
            "possible_renames": renamed, "left_columns": len(lnames), "right_columns": len(rnames)}


def _positions(dataset: dict[str, Any], names: list[str], side: str) -> list[int]:
    folded = [c["name"].casefold().strip() for c in dataset["columns"]]
    out = []
    for name in names:
        key = name.casefold().strip()
        if folded.count(key) != 1:
            raise transform.TransformError(f"The {side} dataset needs exactly one column named '{name}'.")
        out.append(folded.index(key))
    return out


def _compare_values(a: Any, b: Any, tolerance: Decimal) -> dict[str, Any] | None:
    ka, pa = classify(a)
    kb, pb = classify(b)
    if ka == "empty" and kb == "empty":
        return None
    if ka == "empty" or kb == "empty":
        return {"type": "missing_left" if ka == "empty" else "missing_right", "left": a, "right": b}
    if ka in NUMERIC_KINDS and kb in NUMERIC_KINDS:
        delta = pb - pa
        return None if abs(delta) <= tolerance else {"type": "value_changed", "left": a, "right": b, "difference": str(delta)}
    if ka == "date" and kb == "date":
        return None if pa == pb else {"type": "value_changed", "left": a, "right": b, "difference_days": (pb - pa).days}
    if str(a) == str(b):
        return None
    na = re.sub(r"\s+", " ", str(a)).strip().casefold()
    nb = re.sub(r"\s+", " ", str(b)).strip().casefold()
    return {"type": "format_only" if na == nb else "value_changed", "left": a, "right": b}


def compare(store: DatasetStore, left: dict[str, Any], right: dict[str, Any], keys: list[dict[str, str]], *,
            engagement_id: str, user_id: str | None, tolerance: str = "0", fuzzy: bool = True,
            fuzzy_threshold: float = FUZZY_DEFAULT) -> dict[str, Any]:
    started = time.monotonic()
    if not isinstance(keys, list) or not keys:
        raise transform.TransformError("keys must list at least one {left, right} pair.")
    lkeys = _positions(left, [k["left"] for k in keys], "left")
    rkeys = _positions(right, [k["right"] for k in keys], "right")
    if right["row_count"] * right["column_count"] > MAX_JOIN_CELLS:
        raise transform.TransformError(f"The right dataset has more than {MAX_JOIN_CELLS:,} cells; filter it first.")
    schema = schema_diff(left, right)
    common = schema["common_columns"]
    lcommon = _positions(left, common, "left")
    rcommon = _positions(right, common, "right")
    key_names = {k["left"].casefold().strip() for k in keys} | {k["right"].casefold().strip() for k in keys}
    diff_columns = [(c, li, ri) for c, li, ri in zip(common, lcommon, rcommon) if c.casefold().strip() not in key_names]
    tol = Decimal(tolerance)

    right_rows: dict[int, list[Any]] = {}
    index: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    for number, values in store.iter_rows(right["id"]):
        right_rows[number] = values
        key = tuple(normalise_key(values[i]) for i in rkeys)
        if all(k is not None for k in key):
            index[key].append(number)
    left_count: dict[tuple[Any, ...], int] = defaultdict(int)
    left_rows: dict[int, list[Any]] = {}
    for number, values in store.iter_rows(left["id"]):
        left_rows[number] = values
        key = tuple(normalise_key(values[i]) for i in lkeys)
        if all(k is not None for k in key):
            left_count[key] += 1

    matches: list[dict[str, Any]] = []
    claimed: set[int] = set()
    unmatched_left: list[int] = []
    for number, values in left_rows.items():
        key = tuple(normalise_key(values[i]) for i in lkeys)
        lkey_text = [values[i] for i in lkeys]
        partners = index.get(key) if all(k is not None for k in key) else None
        if not partners:
            unmatched_left.append(number)
            continue
        if len(partners) > 1 or left_count[key] > 1:
            claimed.update(partners)
            matches.append({"category": "ambiguous", "left_row": number, "right_row": partners[0], "method": "key",
                            "score": None, "fields": {"key": lkey_text, "right_rows": partners[:20]},
                            "differences": [], "note": f"Key appears {left_count[key]} time(s) on the left and {len(partners)} on the right."})
            continue
        partner = partners[0]
        claimed.add(partner)
        rvalues = right_rows[partner]
        raw_equal = all(str(values[a]) == str(rvalues[b]) for a, b in zip(lkeys, rkeys))
        diffs = []
        for column, li, ri in diff_columns:
            found = _compare_values(values[li], rvalues[ri], tol)
            if found:
                diffs.append({"column": column, **found})
        matches.append({"category": "exact" if raw_equal else "normalised", "left_row": number, "right_row": partner,
                        "method": "key_exact" if raw_equal else "key_normalised", "score": 1.0 if raw_equal else 0.99,
                        "fields": {"key": lkey_text}, "differences": diffs[:DIFF_LIMIT]})
    unmatched_right = [n for n in right_rows if n not in claimed]

    fuzzy_note = None
    if fuzzy:
        if len(unmatched_left) > FUZZY_MAX_UNMATCHED or len(unmatched_right) > FUZZY_MAX_UNMATCHED:
            fuzzy_note = (f"Fuzzy matching was skipped: more than {FUZZY_MAX_UNMATCHED:,} unmatched rows on a side. "
                          "Narrow the data or fix the exact keys first.")
        else:
            matches += _fuzzy(left_rows, right_rows, unmatched_left, unmatched_right, lkeys, rkeys, diff_columns, tol,
                              fuzzy_threshold)
            taken_l = {m["left_row"] for m in matches if m["category"] in {"fuzzy_candidate", "ambiguous"} and m["method"].startswith("fuzzy")}
            taken_r = {m["right_row"] for m in matches if m["category"] in {"fuzzy_candidate", "ambiguous"} and m["method"].startswith("fuzzy")}
            unmatched_left = [n for n in unmatched_left if n not in taken_l]
            unmatched_right = [n for n in unmatched_right if n not in taken_r]
    for number in unmatched_left:
        matches.append({"category": "unmatched_left", "left_row": number, "right_row": None, "method": None, "score": None,
                        "fields": {"key": [left_rows[number][i] for i in lkeys]}, "differences": []})
    for number in unmatched_right:
        matches.append({"category": "unmatched_right", "left_row": None, "right_row": number, "method": None, "score": None,
                        "fields": {"key": [right_rows[number][i] for i in rkeys]}, "differences": []})

    counts: dict[str, int] = defaultdict(int)
    changed = 0
    for m in matches:
        counts[m["category"]] += 1
        changed += bool(m["differences"])
    totals = []
    for column, li, ri in diff_columns:
        a_sum, b_sum, a_n, b_n = Decimal(0), Decimal(0), 0, 0
        for values in left_rows.values():
            kind, parsed = classify(values[li])
            if kind in NUMERIC_KINDS:
                a_sum += parsed
                a_n += 1
        for values in right_rows.values():
            kind, parsed = classify(values[ri])
            if kind in NUMERIC_KINDS:
                b_sum += parsed
                b_n += 1
        if a_n and b_n and a_n >= 0.5 * left["row_count"]:
            totals.append({"column": column, "left_total": str(a_sum), "right_total": str(b_sum),
                           "difference": str(b_sum - a_sum), "left_values": a_n, "right_values": b_n})
    per_column: dict[str, int] = defaultdict(int)
    for m in matches:
        for d in m["differences"]:
            per_column[d["column"]] += 1
    summary = {
        "left": {"id": left["id"], "name": left["name"], "rows": left["row_count"]},
        "right": {"id": right["id"], "name": right["name"], "rows": right["row_count"]},
        "keys": keys, "schema": schema, "counts": dict(counts), "matched_with_differences": changed,
        "differences_by_column": dict(per_column), "totals": totals,
        "fuzzy": {"enabled": fuzzy, "threshold": fuzzy_threshold, "note": fuzzy_note,
                  "policy": "Fuzzy matches are candidates only and are never counted as confirmed."},
        "scope": {"complete": True, "tolerance": tolerance},
    }
    comparison_id = store.record(engagement_id=engagement_id, kind="comparison", inputs=[left["id"], right["id"]], outputs=[],
                                 spec={"keys": keys, "tolerance": tolerance, "fuzzy": fuzzy, "fuzzy_threshold": fuzzy_threshold},
                                 summary=summary, status="COMPLETED", warnings=[], created_by=user_id,
                                 duration_ms=int((time.monotonic() - started) * 1000))
    store.save_matches(comparison_id, matches)
    return {"comparison_id": comparison_id, **summary}


def _norm_text(values: list[Any], positions: list[int]) -> str:
    return " ".join(re.sub(r"[^0-9a-z ]+", "", re.sub(r"\s+", " ", str(values[i])).strip().casefold()) for i in positions)


def _fuzzy(left_rows, right_rows, unmatched_left, unmatched_right, lkeys, rkeys, diff_columns, tol, threshold) -> list[dict[str, Any]]:
    blocks: dict[str, list[tuple[int, str]]] = defaultdict(list)
    for number in unmatched_right:
        text = _norm_text(right_rows[number], rkeys)
        if text:
            blocks[text[:2]].append((number, text))
            blocks["~" + str(len(text) // 4)].append((number, text))
    scored: list[tuple[float, int, int, float | None]] = []
    for number in unmatched_left:
        text = _norm_text(left_rows[number], lkeys)
        if not text:
            continue
        pool = {n: t for n, t in blocks.get(text[:2], []) + blocks.get("~" + str(len(text) // 4), [])}
        best: list[tuple[float, int]] = []
        for r_number, r_text in pool.items():
            matcher = SequenceMatcher(None, text, r_text)
            if matcher.real_quick_ratio() < threshold or matcher.quick_ratio() < threshold:
                continue
            ratio = matcher.ratio()
            if ratio >= threshold:
                best.append((ratio, r_number))
        best.sort(reverse=True)
        if best:
            tie = len(best) > 1 and best[0][0] - best[1][0] <= TIE_MARGIN
            scored.append((best[0][0], number, best[0][1], best[1][0] if tie else None))
    scored.sort(reverse=True)
    out: list[dict[str, Any]] = []
    used_l: set[int] = set()
    used_r: set[int] = set()
    for score, l_number, r_number, tie in scored:
        if l_number in used_l or r_number in used_r:
            continue
        used_l.add(l_number)
        used_r.add(r_number)
        diffs = []
        for column, li, ri in diff_columns:
            found = _compare_values(left_rows[l_number][li], right_rows[r_number][ri], tol)
            if found:
                diffs.append({"column": column, **found})
        out.append({"category": "ambiguous" if tie else "fuzzy_candidate", "left_row": l_number, "right_row": r_number,
                    "method": "fuzzy_text", "score": round(score, 3),
                    "fields": {"left_key": [left_rows[l_number][i] for i in lkeys], "right_key": [right_rows[r_number][i] for i in rkeys]},
                    "differences": diffs[:DIFF_LIMIT],
                    "note": ("Another candidate scored almost as well." if tie else "Similar, not identical. Needs your confirmation.")})
    return out
