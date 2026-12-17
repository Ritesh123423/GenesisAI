"""Audit data analysis tools: profiling, duplicates, anomalies, Benford's Law, reconciliation, sampling."""

from __future__ import annotations

import math
import random
import re
import statistics
from difflib import SequenceMatcher
from itertools import combinations
from collections import Counter, defaultdict
from datetime import datetime
from typing import Any

from audit_agent.tools.cleaner import parse_currency_or_number, parse_date_iso


def _unique_subset(
    items: list[tuple[int, dict[str, Any], int]], target_cents: int, *, max_items: int = 4, min_items: int = 2, node_limit: int = 60000,
) -> list[tuple[int, dict[str, Any], int]] | None:
    """Return a subset only when exactly one bounded combination sums to target."""
    if target_cents <= 0 or not items:
        return None
    ordered = sorted(items, key=lambda x: x[2], reverse=True)
    solutions: list[list[tuple[int, dict[str, Any], int]]] = []
    nodes = 0

    def walk(start: int, remaining: int, chosen: list[tuple[int, dict[str, Any], int]]) -> None:
        nonlocal nodes
        if len(solutions) > 1 or nodes >= node_limit:
            return
        nodes += 1
        if remaining == 0:
            if len(chosen) >= min_items:
                solutions.append(chosen.copy())
            return
        if len(chosen) >= max_items:
            return
        for pos in range(start, len(ordered)):
            cents = ordered[pos][2]
            if cents > remaining:
                continue
            chosen.append(ordered[pos])
            walk(pos + 1, remaining - cents, chosen)
            chosen.pop()
            if len(solutions) > 1:
                return

    walk(0, target_cents, [])
    return solutions[0] if len(solutions) == 1 else None


def _verification_candidates(
    left_rows: list[tuple[int, dict[str, Any]]], right_rows: list[tuple[int, dict[str, Any]]],
    *, l_ref: str | None, r_ref: str | None, l_date: str | None, r_date: str | None,
    l_amount: Any, r_amount: Any, l_narration: str | None, r_narration: str | None,
    tolerance: float,
) -> list[dict[str, Any]]:
    """Find non-authoritative multi-signal pairs for the workbook Queries sheet.

    Candidates are surfaced for review, never consumed as matches. Blocking on
    shared dates, references, amounts, or distinctive narration tokens keeps
    this useful for larger ledgers without comparing every row pair.
    """
    if not left_rows or not right_rows:
        return []
    def norm(value: Any) -> str:
        return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())
    def words(value: Any) -> set[str]:
        return {w for w in re.findall(r"[a-z0-9]{3,}", str(value or "").lower())
                if w not in {"the", "and", "for", "from", "with", "payment", "transfer", "bank", "txn", "transaction"}}
    def ids(value: Any) -> set[str]:
        return {norm(w) for w in re.findall(r"\b(?=[a-z0-9/-]*\d)[a-z0-9][a-z0-9/-]{4,}\b", str(value or "").lower())}
    def amount(row: dict[str, Any], field: Any) -> float | None:
        if isinstance(field, tuple):
            if len(field) >= 5:
                net, pos, neg, type_col, bank_side = field[:5]
                indicator=field[5] if len(field)>5 else None
                debit_incoming=field[6] if len(field)>6 else True
                raw = parse_currency_or_number(row.get(net)) if net else None
                if raw is not None:
                    kind = str(row.get(type_col) or "").lower() if type_col else ""
                    if not bank_side and any(tag in kind for tag in ("payment", "withdraw", "debit")):
                        return -abs(raw)
                    if not bank_side and any(tag in kind for tag in ("receipt", "deposit", "credit")):
                        return abs(raw)
                    mark=str(row.get(indicator) or "").strip().upper()[:1] if indicator else ""
                    if not bank_side and mark in {"D","C"}:
                        return abs(raw) if ((mark=="D")==bool(debit_incoming)) else -abs(raw)
                    return raw
                pos, neg = field[1], field[2]
            else:
                pos, neg = field[:2]
            p = parse_currency_or_number(row.get(pos)) or 0.0 if pos else 0.0
            n = parse_currency_or_number(row.get(neg)) or 0.0 if neg else 0.0
            return round(p - n, 2) if pos or neg else None
        return parse_currency_or_number(row.get(field)) if field else None
    def date(row: dict[str, Any], field: str | None) -> str:
        return str(row.get(field) or "")[:10] if field else ""

    right_index: dict[str, set[int]] = {"date": defaultdict(set), "amount": defaultdict(set),
                                        "id": defaultdict(set), "word": defaultdict(set)}
    for pos, (_, row) in enumerate(right_rows):
        dt = date(row, r_date)
        if dt: right_index["date"][dt].add(pos)
        amt = amount(row, r_amount)
        if amt is not None:
            cents = round(amt * 100)
            for c in range(cents - 1, cents + 2): right_index["amount"][c].add(pos)
        refval = row.get(r_ref) if r_ref else ""
        for key in ids(refval) | ids(row.get(r_narration) if r_narration else ""):
            right_index["id"][key[:4]].add(pos)
        for word in words(row.get(r_narration) if r_narration else ""):
            right_index["word"][word].add(pos)

    candidates: list[dict[str, Any]] = []
    for left_idx, left in left_rows:
        blocking_hits: dict[int, set[str]] = defaultdict(set)
        dt = date(left, l_date)
        if dt:
            for pos in right_index["date"].get(dt, set()): blocking_hits[pos].add("date")
        amt = amount(left, l_amount)
        if amt is not None:
            cents = round(amt * 100)
            for c in range(cents - 1, cents + 2):
                for pos in right_index["amount"].get(c, set()): blocking_hits[pos].add("amount")
        left_ids = ids(left.get(l_ref) if l_ref else "") | ids(left.get(l_narration) if l_narration else "")
        for key in left_ids:
            for pos in right_index["id"].get(key[:4], set()): blocking_hits[pos].add("reference_or_narration_key")
        left_words = words(left.get(l_narration) if l_narration else "")
        for word in left_words:
            bucket = right_index["word"].get(word, set())
            if len(bucket) <= 50:
                for pos in bucket: blocking_hits[pos].add("narration_token")

        for pos, blocks in blocking_hits.items():
            if len(blocks) < 2 and "amount" not in blocks:
                continue
            right_idx, right = right_rows[pos]
            la, ra = amount(left, l_amount), amount(right, r_amount)
            ld, rd = date(left, l_date), date(right, r_date)
            ref_l = norm(left.get(l_ref)) if l_ref else ""
            ref_r = norm(right.get(r_ref)) if r_ref else ""
            narration_l = str(left.get(l_narration) or "") if l_narration else ""
            narration_r = str(right.get(r_narration) or "") if r_narration else ""
            txt_l, txt_r = norm(narration_l), norm(narration_r)
            similarity = SequenceMatcher(None, txt_l, txt_r).ratio() if txt_l and txt_r else 0.0
            ref_match = bool(ref_l and ref_r and ref_l == ref_r)
            fuzzy_ref = False
            if not ref_match:
                left_keys = ids(f"{(left.get(l_ref) if l_ref else '') or ''} {narration_l}")
                right_keys = ids(f"{(right.get(r_ref) if r_ref else '') or ''} {narration_r}")
                fuzzy_ref = any(SequenceMatcher(None, a, b).ratio() >= 0.88 for a in left_keys for b in right_keys)
            date_match = bool(ld and rd and ld == rd)
            amount_match = la is not None and ra is not None and abs(la - ra) <= tolerance
            narration_match = similarity >= 0.72 or bool(words(narration_l) and words(narration_r) and
                len(words(narration_l) & words(narration_r)) / max(1, len(words(narration_l) | words(narration_r))) >= 0.55)
            signals = []
            if ref_match: signals.append("reference")
            elif fuzzy_ref: signals.append("narration_reference_fuzzy")
            if date_match: signals.append("date")
            if amount_match: signals.append("amount")
            if narration_match: signals.append("narration")
            # Weak single-signal pairs are not useful review queries.
            if not signals or (len(signals) == 1 and signals[0] != "amount"):
                continue
            matched_combinations = (["amount"] if signals == ["amount"] else []) + [" + ".join(combo) for size in range(2, len(signals) + 1)
                                    for combo in combinations(signals, size)]
            weights = {"reference": .4, "narration_reference_fuzzy": .35, "date": .2,
                       "amount": .25, "narration": .2}
            confidence = min(.99, round(sum(weights[s] for s in signals), 2))
            candidates.append({
                "left_row_number": left.get("source_row", left.get("__source_row__", left_idx + 2)),
                "right_row_number": right.get("source_row", right.get("__source_row__", right_idx + 2)),
                "confidence": confidence, "status": "REVIEW_REQUIRED",
                "criteria": signals, "matching_combinations": matched_combinations,
                "narration_similarity": round(similarity, 3),
                "amount_variance": round(la - ra, 2) if la is not None and ra is not None else None,
                "left_amount": la, "right_amount": ra, "left_date": ld, "right_date": rd,
                "left_narration": narration_l, "right_narration": narration_r,
                "left": left, "right": right,
            })
    candidates.sort(key=lambda c: (-c["confidence"], -c["narration_similarity"], c["left_row_number"]))
    # Cap to the top 3 alternatives per book row; retain ambiguity for review.
    counts: dict[int, int] = defaultdict(int)
    result=[]
    for candidate in candidates:
        row_no=candidate["left_row_number"]
        if counts[row_no] < 3:
            result.append(candidate); counts[row_no] += 1
    best_by_left: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for candidate in result: best_by_left[candidate["left_row_number"]].append(candidate)
    for group in best_by_left.values():
        if len(group) > 1 and group[0]["confidence"] == group[1]["confidence"]:
            for candidate in group:
                if candidate["confidence"] == group[0]["confidence"]:
                    candidate["status"] = "AMBIGUOUS_REVIEW"
    return result

BENFORD_EXPECTED = {
    1: 0.30103,
    2: 0.17609,
    3: 0.12494,
    4: 0.09691,
    5: 0.07918,
    6: 0.06695,
    7: 0.05799,
    8: 0.05115,
    9: 0.04576,
}


def profile_dataset(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate summary statistics and column profiles for an audit dataset."""
    if not records:
        return {"row_count": 0, "columns": {}}

    columns = list(records[0].keys())
    profile: dict[str, Any] = {}

    for col in columns:
        values = [r.get(col) for r in records]
        non_null = [v for v in values if v is not None and v != ""]
        nums = [n for n in (parse_currency_or_number(v) for v in non_null) if n is not None]

        col_info: dict[str, Any] = {
            "non_null_count": len(non_null),
            "null_count": len(values) - len(non_null),
            "unique_count": len({str(v) for v in non_null}),
        }
        if nums and len(nums) >= max(1, int(len(non_null) * 0.7)):
            col_info["type"] = "numeric"
            col_info["sum"] = round(sum(nums), 2)
            col_info["min"] = round(min(nums), 2)
            col_info["max"] = round(max(nums), 2)
            col_info["mean"] = round(statistics.mean(nums), 2)
            col_info["median"] = round(statistics.median(nums), 2)
            col_info["stdev"] = round(statistics.stdev(nums), 2) if len(nums) > 1 else 0.0
        else:
            col_info["type"] = "categorical_or_text"
            top = Counter(str(v) for v in non_null).most_common(5)
            col_info["top_values"] = [{"value": k, "count": c} for k, c in top]

        profile[col] = col_info

    return {"row_count": len(records), "column_count": len(columns), "columns": profile}


def detect_duplicates(
    records: list[dict[str, Any]],
    key_fields: list[str],
) -> dict[str, Any]:
    """Detect duplicate records based on one or more key fields (e.g. invoice_id, or vendor + amount)."""
    groups: dict[tuple[str, ...], list[dict[str, Any]]] = defaultdict(list)
    for idx, row in enumerate(records):
        key = tuple(str(row.get(f, "")).strip().lower() for f in key_fields)
        if any(key):
            groups[key].append({"row_index": idx, **row})

    duplicate_groups = [
        {"key": dict(zip(key_fields, k)), "count": len(rows), "rows": rows}
        for k, rows in groups.items()
        if len(rows) > 1
    ]
    return {
        "key_fields": key_fields,
        "duplicate_group_count": len(duplicate_groups),
        "total_duplicate_rows": sum(g["count"] for g in duplicate_groups),
        "duplicates": duplicate_groups,
    }


def _benford_test(amounts: list[float]) -> dict[str, Any]:
    """Run Benford's Law first-digit analysis on positive non-zero amounts."""
    digits: list[int] = []
    for amt in amounts:
        val = abs(amt)
        if val <= 0:
            continue
        first_char = f"{val:.10f}".lstrip("0.").replace(".", "")[:1]
        if first_char and first_char.isdigit() and int(first_char) in BENFORD_EXPECTED:
            digits.append(int(first_char))

    n = len(digits)
    if n < 10:
        return {"applicable": False, "reason": "Need at least 10 non-zero amounts for Benford's Law.", "sample_size": n}

    counts = Counter(digits)
    chi_square = 0.0
    breakdown: dict[str, dict[str, float]] = {}
    for d in range(1, 10):
        obs_pct = counts.get(d, 0) / n
        exp_pct = BENFORD_EXPECTED[d]
        exp_count = exp_pct * n
        chi_square += ((counts.get(d, 0) - exp_count) ** 2) / exp_count
        breakdown[str(d)] = {
            "observed_pct": round(obs_pct * 100, 2),
            "expected_pct": round(exp_pct * 100, 2),
            "diff_pct": round((obs_pct - exp_pct) * 100, 2),
        }

    # Critical value for df=8 at p=0.05 is 15.507
    return {
        "applicable": True,
        "sample_size": n,
        "chi_square": round(chi_square, 3),
        "critical_value_p05": 15.507,
        "significant_deviation": chi_square > 15.507,
        "digits": breakdown,
    }


def detect_anomalies(
    records: list[dict[str, Any]],
    amount_field: str = "amount",
    date_field: str | None = "date",
    z_threshold: float = 2.0,
) -> dict[str, Any]:
    """Detect statistical outliers, round-dollar amounts, weekend postings, and Benford's Law deviations."""
    parsed_amounts: list[tuple[int, float, dict[str, Any]]] = []
    for idx, row in enumerate(records):
        amt = parse_currency_or_number(row.get(amount_field))
        if amt is not None:
            parsed_amounts.append((idx, amt, row))

    if not parsed_amounts:
        return {"error": f"No valid numeric values found in '{amount_field}'"}

    vals = [a for _, a, _ in parsed_amounts]
    mean = statistics.mean(vals)
    stdev = statistics.stdev(vals) if len(vals) > 1 else 0.0

    outliers: list[dict[str, Any]] = []
    round_amounts: list[dict[str, Any]] = []
    negative_amounts: list[dict[str, Any]] = []
    weekend_postings: list[dict[str, Any]] = []

    for idx, amt, row in parsed_amounts:
        if stdev > 0:
            z = (amt - mean) / stdev
            if abs(z) >= z_threshold:
                outliers.append({"row_index": idx, "amount": amt, "z_score": round(z, 2), "record": row})

        if amt >= 1000 and amt % 1000 == 0:
            round_amounts.append({"row_index": idx, "amount": amt, "record": row})

        if amt < 0:
            negative_amounts.append({"row_index": idx, "amount": amt, "record": row})

        if date_field and row.get(date_field):
            try:
                dt = datetime.strptime(str(row[date_field])[:10], "%Y-%m-%d")
                if dt.weekday() >= 5:
                    weekend_postings.append(
                        {"row_index": idx, "date": str(row[date_field]), "day": dt.strftime("%A"), "record": row}
                    )
            except ValueError:
                pass

    return {
        "amount_field": amount_field,
        "total_analyzed": len(parsed_amounts),
        "mean": round(mean, 2),
        "stdev": round(stdev, 2),
        "outliers": outliers,
        "round_thousand_amounts": round_amounts,
        "negative_amounts": negative_amounts,
        "weekend_postings": weekend_postings,
        "benford_analysis": _benford_test(vals),
    }


def reconcile_datasets(
    left_records: list[dict[str, Any]],
    right_records: list[dict[str, Any]],
    left_key: str,
    right_key: str,
    left_amount_field: str = "amount",
    right_amount_field: str = "amount",
    tolerance: float = 0.01,
) -> dict[str, Any]:
    """Perform a 2-way reconciliation between two datasets (e.g., General Ledger vs. Bank Statement)."""
    left_map: dict[str, list[dict[str, Any]]] = defaultdict(list)
    right_map: dict[str, list[dict[str, Any]]] = defaultdict(list)

    for row in left_records:
        key = str(row.get(left_key, "")).strip().lower()
        if key:
            left_map[key].append(row)

    for row in right_records:
        key = str(row.get(right_key, "")).strip().lower()
        if key:
            right_map[key].append(row)

    matched: list[dict[str, Any]] = []
    variances: list[dict[str, Any]] = []
    unmatched_left: list[dict[str, Any]] = []
    unmatched_right: list[dict[str, Any]] = []

    all_keys = sorted(set(left_map.keys()) | set(right_map.keys()))
    for key in all_keys:
        l_rows = left_map.get(key, [])
        r_rows = right_map.get(key, [])
        if l_rows and not r_rows:
            unmatched_left.extend(l_rows)
            continue
        if r_rows and not l_rows:
            unmatched_right.extend(r_rows)
            continue

        l_sum = sum(parse_currency_or_number(r.get(left_amount_field)) or 0.0 for r in l_rows)
        r_sum = sum(parse_currency_or_number(r.get(right_amount_field)) or 0.0 for r in r_rows)
        diff = round(l_sum - r_sum, 2)
        if abs(diff) <= tolerance:
            matched.append({"key": key, "left_total": round(l_sum, 2), "right_total": round(r_sum, 2)})
        else:
            variances.append(
                {
                    "key": key,
                    "left_total": round(l_sum, 2),
                    "right_total": round(r_sum, 2),
                    "variance": diff,
                }
            )

    return {
        "left_key": left_key,
        "right_key": right_key,
        "matched_count": len(matched),
        "variance_count": len(variances),
        "unmatched_left_count": len(unmatched_left),
        "unmatched_right_count": len(unmatched_right),
        "variances": variances,
        "unmatched_left": unmatched_left,
        "unmatched_right": unmatched_right,
    }


def multi_pass_reconcile(
    left_records: list[dict[str, Any]],
    right_records: list[dict[str, Any]],
    left_ref_field: str | None = None,
    right_ref_field: str | None = None,
    left_date_field: str | None = None,
    right_date_field: str | None = None,
    left_amount_field: str | None = None,
    right_amount_field: str | None = None,
    tolerance: float = 0.01,
    date_window_days: int = 5,
    max_combination_size: int = 6,
    reference_window_days: int = 90,
    left_debit_is_incoming: bool = True,
    left_debit_field: str | None = None,
    left_credit_field: str | None = None,
    right_debit_field: str | None = None,
    right_credit_field: str | None = None,
    left_narration_field: str | None = None,
    right_narration_field: str | None = None,
    allow_grouped_date_totals: bool = True,
    case_insensitive_ref: bool = True,
    allow_unconfirmed_date_amount: bool = False,
    expose_views: bool = False,
) -> dict[str, Any]:
    """Reconcile transaction tables with conservative one-to-one, multi-pass rules.

    ``expose_views`` adds ``engine_views`` (the lines still open, read the engine's own way) for the additional matching stages
    in ``bank_stages``; it is off by default so the result of a plain call is unchanged."""
    def choose(rows: list[dict[str, Any]], explicit: str | None, groups: tuple[tuple[str, ...], ...]) -> str | None:
        if not rows:
            return explicit
        cols = list(rows[0])
        if explicit and explicit in cols:
            return explicit
        norm_col={re.sub(r"[^a-z0-9]+","_",c.lower()).strip("_"):c for c in cols}
        normalized_explicit=re.sub(r"[^a-z0-9]+","_",explicit.lower()).strip("_") if explicit else ""
        if normalized_explicit in norm_col:
            return norm_col[normalized_explicit]
        for group in groups:
            for c in cols:
                normalized=re.sub(r"[^a-z0-9]+","_",c.lower()).strip("_")
                if any(token in normalized for token in group):
                    return c
        return None

    ref_groups = (("utr", "bank_ref", "payment_reference"), ("reference", "ref", "cheque", "voucher"), ("invoice",))
    date_groups = (("posting_date", "value_date", "transaction_date"), ("date",))
    amount_groups = (("signed_amount", "net_amount"), ("bank_amount", "corrected_bank_amount"), ("amount",), ("total",))
    narr_groups = (("narration", "description", "particular", "memo", "details", "remarks"), ("vendor_customer_name", "vendor_name", "payee", "beneficiary", "counterparty"))
    l_ref, r_ref = choose(left_records, left_ref_field, ref_groups), choose(right_records, right_ref_field, ref_groups)
    l_date, r_date = choose(left_records, left_date_field, date_groups), choose(right_records, right_date_field, date_groups)
    l_account=choose(left_records,None,(("bank_account","account_number","account_no","account code"),))
    r_account=choose(right_records,None,(("account_number","bank_account","account_no","account code"),))
    l_narr = choose(left_records, left_narration_field, narr_groups)
    r_narr = choose(right_records, right_narration_field, narr_groups)
    if l_narr == "corresponding_main_account_description":
        l_narr = choose(left_records, None, (("vendor_customer_name", "vendor_name", "payment_reference"),))
    l_party_col=choose(left_records,None,(("vendor_customer_name","party_name","vendor_name","customer_name","payee","ledger_name"),))

    def amount_fields(rows: list[dict[str, Any]], explicit: str | None, side: str,
                      explicit_debit: str | None, explicit_credit: str | None) -> tuple[str | None, str | None, str | None]:
        cols = list(rows[0]) if rows else []
        for field, label in ((explicit, "amount"), (explicit_debit, "debit"), (explicit_credit, "credit")):
            if field and field not in cols:
                raise ValueError(f"Invalid {side} {label} field '{field}'. Available columns: {cols}")
        net = choose(rows, explicit, amount_groups)
        def select_qualified(names: tuple[str, ...]) -> str | None:
            matches: list[tuple[int, int, int, str]] = []
            for order, column in enumerate(cols):
                normalized = re.sub(r"[^a-z0-9]+", "_", column.lower()).strip("_")
                words = set(normalized.split("_"))
                for alias in names:
                    parts = alias.split("_")
                    if normalized == alias:
                        matches.append((0, len(normalized), order, column))
                    elif re.search(r"(?:^|_)" + re.escape(alias) + r"(?:_|$)", normalized):
                        matches.append((1, len(normalized), order, column))
                    elif len(parts) == 1 and alias in words:
                        matches.append((1, len(normalized), order, column))
            return min(matches)[3] if matches else None

        if explicit_debit or explicit_credit:
            debit, credit = explicit_debit, explicit_credit
            deposit, withdrawal = explicit_credit, explicit_debit
        else:
            deposit = select_qualified(("deposit", "deposits", "received", "receipt", "receipts", "credit", "paid_in"))
            withdrawal = select_qualified(("withdrawal", "withdrawals", "debit", "paid_out", "paid", "payments", "payment"))
            debit = select_qualified(("debit", "dr", "withdrawal", "withdrawals", "paid_out", "paid", "payments", "payment"))
            credit = select_qualified(("credit", "cr", "deposit", "deposits", "received", "receipt", "receipts", "paid_in"))
        if side=="left" and debit and credit:
            pos,neg=(debit,credit) if left_debit_is_incoming else (credit,debit)
        else:
            pos=deposit or credit or debit
            neg=withdrawal or debit or credit
            if pos==neg: neg=None
        if not net and not pos and not neg:
            raise ValueError(f"Could not identify an amount column for the {side} dataset.")
        return net, pos, neg

    l_net, l_pos, l_neg = amount_fields(left_records, left_amount_field, "left", left_debit_field, left_credit_field)
    r_net, r_pos, r_neg = amount_fields(right_records, right_amount_field, "right", right_debit_field, right_credit_field)
    l_type = choose(left_records, None, (("type_of_transaction", "transaction_type"),))
    l_indicator=choose(left_records,None,(("dr_cr","drcr","debit_credit","credit_debit","dr_or_cr"),))
    l_payment_method = choose(left_records, None, (("method_of_payment", "payment_method", "mode_of_payment"),))

    # These helpers run inside candidate and grouped-allocation loops. Cache
    # parsing/normalisation by row so large ledgers do not repeatedly parse the
    # same date, amount, or account thousands of times.
    _date_cache: dict[tuple[int, str | None], str] = {}
    _date_ordinal_cache: dict[tuple[int, str | None], int | None] = {}
    _amount_cache: dict[tuple[int, str], float | None] = {}
    _account_cache: dict[tuple[int, str | None], str] = {}

    def account_key(row: dict[str,Any], field: str | None) -> str:
        cache_key = (id(row), field)
        if cache_key in _account_cache: return _account_cache[cache_key]
        if not field or not row.get(field): return ""
        raw=str(row.get(field) or "").strip().lower()
        digits=re.sub(r"\D","",raw)
        value = digits[-4:] if len(digits)>=4 else re.sub(r"[^a-z0-9]","",raw)
        _account_cache[cache_key] = value
        return value

    def signed(row: dict[str, Any], side: str) -> float | None:
        cache_key = (id(row), side)
        if cache_key in _amount_cache: return _amount_cache[cache_key]
        net, pos, neg = (l_net, l_pos, l_neg) if side == "left" else (r_net, r_pos, r_neg)
        if net and row.get(net) not in (None, ""):
            value = parse_currency_or_number(row.get(net))
            if value is not None:
                if side == "left" and l_type:
                    kind = str(row.get(l_type) or "").lower()
                    if "payment" in kind or "withdraw" in kind or "debit" in kind:
                        result = -abs(value); _amount_cache[cache_key] = result; return result
                    if "receipt" in kind or "deposit" in kind or "credit" in kind:
                        result = abs(value); _amount_cache[cache_key] = result; return result
                if side == "left" and l_indicator:
                    mark=str(row.get(l_indicator) or "").strip().upper()[:1]
                    if mark in {"D","C"}:
                        result = abs(value) if ((mark=="D")==bool(left_debit_is_incoming)) else -abs(value)
                        _amount_cache[cache_key] = result; return result
                result = round(value, 2); _amount_cache[cache_key] = result; return result
        if pos or neg:
            if not any(row.get(c) not in (None, "") for c in (pos, neg) if c):
                _amount_cache[cache_key] = None
                return None
            credit = parse_currency_or_number(row.get(pos)) or 0.0 if pos else 0.0
            debit = parse_currency_or_number(row.get(neg)) or 0.0 if neg else 0.0
            result = round(credit - debit, 2); _amount_cache[cache_key] = result; return result
        _amount_cache[cache_key] = None
        return None

    def date_value(row: dict[str, Any], field: str | None) -> str:
        cache_key = (id(row), field)
        if cache_key not in _date_cache:
            _date_cache[cache_key] = parse_date_iso(row.get(field)) or "" if field else ""
        return _date_cache[cache_key]

    def date_ordinal(row: dict[str, Any], field: str | None) -> int | None:
        cache_key = (id(row), field)
        if cache_key not in _date_ordinal_cache:
            text = date_value(row, field)
            if text:
                try: _date_ordinal_cache[cache_key] = datetime.fromisoformat(text).date().toordinal()
                except ValueError: _date_ordinal_cache[cache_key] = None
            else:
                _date_ordinal_cache[cache_key] = None
        return _date_ordinal_cache[cache_key]

    def has_amount(row:dict[str,Any], side:str) -> bool:
        net,pos,neg=(l_net,l_pos,l_neg) if side=="left" else (r_net,r_pos,r_neg)
        return signed(row,side) is not None
    l_account_keys={account_key(r,l_account) for r in left_records if account_key(r,l_account) and date_value(r,l_date) and has_amount(r,"left")}
    r_account_keys={account_key(r,r_account) for r in right_records if account_key(r,r_account) and date_value(r,r_date) and has_amount(r,"right")}
    multi_account_scope=len(l_account_keys)>1 or len(r_account_keys)>1
    def same_account(lr: dict[str,Any], rr: dict[str,Any]) -> bool:
        if not multi_account_scope: return True
        lk=account_key(lr,l_account); rk=account_key(rr,r_account)
        return bool(lk and rk and lk==rk)

    def reference_date_ok(lr: dict[str,Any], rr: dict[str,Any]) -> bool:
        ld,rd=date_value(lr,l_date),date_value(rr,r_date)
        try:return abs((datetime.strptime(ld,"%Y-%m-%d")-datetime.strptime(rd,"%Y-%m-%d")).days)<=max(0,int(reference_window_days))
        except ValueError:return True

    def token_set(row: dict[str, Any], ref: str | None, narration: str | None) -> set[str]:
        # Use identifier-like tokens from both dedicated reference cells and narration.
        text = " ".join(str(row.get(c) or "") for c in (narration,) if c)
        found = set()
        for token in re.findall(r"(?i)\b[a-z0-9][a-z0-9/-]{6,}\b", text):
            compact = re.sub(r"[^a-z0-9]", "", token.lower())
            if len(compact) >= 8 and any(ch.isalpha() for ch in compact) and any(ch.isdigit() for ch in compact):
                found.add(compact)
            elif len(compact) >= 10 and compact.isdigit():
                found.add(compact)
        # Keep a normalized full reference even when it is a short but explicit value.
        if ref and row.get(ref):
            raw_explicit = re.sub(r"[^a-zA-Z0-9]", "", str(row[ref]))
            explicit = raw_explicit.lower() if case_insensitive_ref else raw_explicit
            if len(explicit) >= 3:
                found.add(explicit)
        return found

    # Exclude cover, opening/closing balance and blank rows from transaction populations.
    def valid_transaction(row: dict[str, Any], side: str) -> bool:
        return bool(date_value(row, l_date if side == "left" else r_date)) and signed(row, side) is not None
    left_all = [(i, row) for i, row in enumerate(left_records) if valid_transaction(row, "left")]
    right_all = [(i, row) for i, row in enumerate(right_records) if valid_transaction(row, "right")]
    rem_left, rem_right = list(left_all), list(right_all)
    pass1: list[dict[str, Any]] = []
    pass2: list[dict[str, Any]] = []
    used_left: set[int] = set()
    used_right: set[int] = set()

    # Pass 1: unique reference in either a reference column or transaction narration.
    l_tokens = {i: token_set(row, l_ref, l_narr) for i, row in left_all}
    r_tokens = {i: token_set(row, r_ref, r_narr) for i, row in right_all}
    lc, rc = Counter(t for ts in l_tokens.values() for t in ts), Counter(t for ts in r_tokens.values() for t in ts)
    right_by_token: dict[str, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for idx, row in right_all:
        for token in r_tokens[idx]:
            if lc[token] == rc[token] == 1:
                right_by_token[token].append((idx, row))
    for li, lr in left_all:
        hits = {(ri, id(rr)) for token in l_tokens[li] if lc[token] == rc[token] == 1
                for ri, rr in right_by_token.get(token, []) if ri not in used_right and same_account(lr,rr)
                and reference_date_ok(lr,rr)}
        if len(hits) != 1:
            continue
        ri, _ = next(iter(hits))
        rr = right_records[ri]
        la, ra = signed(lr, "left"), signed(rr, "right")
        ld, rd = date_value(lr, l_date), date_value(rr, r_date)
        category = "Reference Matched" if abs(la-ra) <= tolerance and ld == rd else (
            "Amount Mismatch" if abs(la-ra) > tolerance else "Date Mismatch")
        pass1.append({"match_type":"unique_reference_or_narration_key", "category":category,
                      "reference":next((t for t in l_tokens[li] & r_tokens[ri] if lc[t] == rc[t] == 1), ""),
                      "left_amount":la,"right_amount":ra,"variance":round(la-ra,2),"left":lr,"right":rr})
        used_left.add(li); used_right.add(ri)

    rem_left = [(i,r) for i,r in left_all if i not in used_left]
    rem_right = [(i,r) for i,r in right_all if i not in used_right]

    # Pass 2: same signed amount and a configurable posting-date window.
    # Use mutual best candidates; ties remain unresolved instead of being guessed.
    def party_similarity(book_row: dict[str, Any], bank_row: dict[str, Any]) -> float:
        party = str(book_row.get(l_party_col) or "") if l_party_col else ""
        narr = str(bank_row.get(r_narr) or "") if r_narr else ""
        if not party or not narr:
            return 0.0
        def words(value: str) -> set[str]:
            stop={"private","pvt","limited","ltd","llp","inc","corp","company","the","and","of","bank","india","mr","mrs","shri","smt"}
            return {w for w in re.findall(r"[a-z0-9]+",value.lower()) if len(w)>2 and w not in stop and not w.isdigit()}
        a,b=words(party),words(narr)
        if not a or not b: return 0.0
        shared=sum(1 for x in a if any(x==y or (len(x)>=5 and len(y)>=5 and (x.startswith(y) or y.startswith(x))) for y in b))
        token_score=shared/max(1,min(len(a),len(b)))
        text_score=SequenceMatcher(None," ".join(sorted(a))," ".join(sorted(b))).ratio()
        return max(token_score,text_score if text_score>=0.78 else 0.0)

    def narration_overlap(left_row: dict[str, Any], right_row: dict[str, Any]) -> float:
        left_text = str(left_row.get(l_narr) or "") if l_narr else ""
        right_text = str(right_row.get(r_narr) or "") if r_narr else ""
        if not left_text or not right_text:
            return 0.0
        left_words = {w for w in re.findall(r"[a-z0-9]+", left_text.lower()) if len(w) > 2}
        right_words = {w for w in re.findall(r"[a-z0-9]+", right_text.lower()) if len(w) > 2}
        if not left_words or not right_words:
            return 0.0
        overlap = len(left_words & right_words) / max(1, len(left_words | right_words))
        text_score = SequenceMatcher(None, left_text.lower(), right_text.lower()).ratio()
        return max(overlap, text_score if text_score >= 0.72 else 0.0)

    def has_corroboration(left_row: dict[str, Any], right_row: dict[str, Any]) -> bool:
        # Matching amount and a nearby date are not sufficient evidence by
        # themselves: require a shared identifier or meaningful narration overlap.
        left_tokens = token_set(left_row, l_ref, l_narr)
        right_tokens = token_set(right_row, r_ref, r_narr)
        if left_tokens & right_tokens:
            return True
        return narration_overlap(left_row, right_row) >= 0.35

    window=max(0,int(date_window_days))
    tolerance=max(0.0,float(tolerance))
    def date_amt_candidates(left_side: list[tuple[int,dict[str,Any]]], right_side: list[tuple[int,dict[str,Any]]]):
        by_amount: dict[int,list[tuple[int,dict[str,Any]]]]=defaultdict(list)
        for ri,rr in right_side:
            amt=signed(rr,"right")
            if amt is not None: by_amount[round(amt*100)].append((ri,rr))
        candidates={}
        reverse={}
        for li,lr in left_side:
            la=signed(lr,"left"); ld=date_value(lr,l_date)
            if la is None or not ld: continue
            try: day=datetime.strptime(ld,"%Y-%m-%d")
            except ValueError: continue
            options=[]
            for cents in range(round((la-tolerance)*100),round((la+tolerance)*100)+1):
                for ri,rr in by_amount.get(cents,[]):
                    rd=date_value(rr,r_date)
                    try: gap=abs((day-datetime.strptime(rd,"%Y-%m-%d")).days)
                    except ValueError: continue
                    corroborated = has_corroboration(lr, rr)
                    if gap<=window and same_account(lr,rr) and (corroborated or allow_unconfirmed_date_amount):
                        sim=party_similarity(lr,rr)
                        options.append((gap,-sim,ri,rr,corroborated))
            if options:
                options.sort(key=lambda x:(x[0],x[1]))
                best_rank=options[0][:2]
                best=[x for x in options if x[:2]==best_rank]
                candidates[li]=(lr,best_rank,best)
                for _,_,ri,rr,_ in best: reverse.setdefault(ri,[]).append((li,lr,best_rank))
        accepted=[]
        for li,(lr,rank,opts) in candidates.items():
            if len(opts)!=1: continue
            _,_,ri,rr,corroborated=opts[0]
            left_bests=[x for x in reverse.get(ri,[]) if x[2]==rank]
            if len(left_bests)!=1: continue
            accepted.append((li,lr,ri,rr,corroborated))
        return accepted

    while True:
        rem_left_now=[(i,r) for i,r in rem_left if i not in used_left]
        rem_right_now=[(i,r) for i,r in rem_right if i not in used_right]
        accepted=date_amt_candidates(rem_left_now,rem_right_now)
        if not accepted: break
        for li,lr,ri,rr,corroborated in accepted:
            if li in used_left or ri in used_right: continue
            la,ra=signed(lr,"left"),signed(rr,"right")
            ld,rd=date_value(lr,l_date),date_value(rr,r_date)
            left_ref_value=re.sub(r"[^a-zA-Z0-9]","",str(lr.get(l_ref) or "")) if l_ref else ""
            right_ref_value=re.sub(r"[^a-zA-Z0-9]","",str(rr.get(r_ref) or "")) if r_ref else ""
            if case_insensitive_ref:
                left_ref_value,right_ref_value=left_ref_value.lower(),right_ref_value.lower()
            ref_conflict=bool(left_ref_value and right_ref_value and left_ref_value!=right_ref_value)
            pass2.append({"match_type":"date_and_amount_window","category":"Reference Mismatch" if ref_conflict else "Date & Amount Matched",
                          "confirmation_required":not corroborated,
                          "date":ld,"left_date":ld,"right_date":rd,"date_gap_days":abs((datetime.strptime(ld,"%Y-%m-%d")-datetime.strptime(rd,"%Y-%m-%d")).days),
                          "left_amount":la,"right_amount":ra,"variance":round(la-ra,2),"left":lr,"right":rr})
            used_left.add(li); used_right.add(ri)
    rem_left = [(i,r) for i,r in left_all if i not in used_left]
    rem_right = [(i,r) for i,r in right_all if i not in used_right]

    # Amount-only candidates require a unique amount on both sides. They are
    # surfaced for review even without reference/narration corroboration; the
    # date difference stays explicit and no coincidence is silently cleared.
    pass3: list[dict[str, Any]] = []
    if allow_unconfirmed_date_amount:
        left_amounts: dict[int, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
        right_amounts: dict[int, list[tuple[int, dict[str, Any]]]] = defaultdict(list)
        for li, lr in rem_left:
            amount = signed(lr, "left")
            if amount is not None:
                left_amounts[round(amount * 100)].append((li, lr))
        for ri, rr in rem_right:
            amount = signed(rr, "right")
            if amount is not None:
                right_amounts[round(amount * 100)].append((ri, rr))
        for cents in sorted(set(left_amounts) & set(right_amounts)):
            ls, rs = left_amounts[cents], right_amounts[cents]
            if len(ls) != 1 or len(rs) != 1:
                continue
            li, lr = ls[0]; ri, rr = rs[0]
            if not same_account(lr, rr):
                continue
            corroborated = has_corroboration(lr, rr)
            ld, rd = date_value(lr, l_date), date_value(rr, r_date)
            if not ld or not rd or ld == rd:
                continue
            gap = abs((datetime.strptime(ld, "%Y-%m-%d") - datetime.strptime(rd, "%Y-%m-%d")).days)
            if gap > max(0, int(reference_window_days)):
                continue
            pass3.append({"match_type":"unique_amount_only_review_candidate","category":"Amount Matched — date differs",
                          "confirmation_required":True,"corroborated":corroborated,
                          "review_reason":"date differs; confirm by source evidence" if corroborated else "unique amount only; confirm transaction identity",
                          "left_date":ld,"right_date":rd,"date_gap_days":gap,
                          "left_amount":signed(lr, "left"),"right_amount":signed(rr, "right"),"variance":0.0,
                          "left":lr,"right":rr})
            used_left.add(li); used_right.add(ri)
        rem_left = [(i,r) for i,r in rem_left if i not in used_left]
        rem_right = [(i,r) for i,r in rem_right if i not in used_right]

    # Bulk split / batch matching. We record a grouped tie only for a unique
    # exact subset with matching direction and a close posting date. The source
    # lines remain visible in the grouped workpaper for allocation review.
    max_combo=max(2,min(28,int(max_combination_size)))
    grouped_matches: list[dict[str, Any]] = []
    grouped_left: set[int] = set(); grouped_right: set[int] = set()
    pending_l=[(i,r) for i,r in rem_left]; pending_r=[(i,r) for i,r in rem_right]

    def sign_of(value: float | None) -> int:
        return 1 if value is not None and value > 0 else (-1 if value is not None and value < 0 else 0)
    def day_gap(a: dict[str,Any], b: dict[str,Any], left_side: bool=True) -> int | None:
        da=date_ordinal(a,l_date if left_side else r_date)
        db=date_ordinal(b,r_date if left_side else l_date)
        return abs(da-db) if da is not None and db is not None else None
    def append_bulk(day: str, litems: list[tuple[int,dict[str,Any]]], ritems: list[tuple[int,dict[str,Any]]], method: str) -> None:
        ltotal=round(sum(signed(row,"left") or 0 for _,row in litems),2)
        rtotal=round(sum(signed(row,"right") or 0 for _,row in ritems),2)
        grouped_matches.append({"date":day,"category":"Grouped exact total — transaction allocation review",
            "method":method,"left_count":len(litems),"right_count":len(ritems),"left_total":ltotal,
            "right_total":rtotal,"variance":round(ltotal-rtotal,2),
            "left_records":[r for _,r in litems],"right_records":[r for _,r in ritems]})
        grouped_left.update(i for i,_ in litems); grouped_right.update(i for i,_ in ritems)

    # The books may list individual cheque receipts while the statement shows
    # one clearing batch. Use the explicit payment-method field, exact amounts,
    # same account and a one-day window; never infer a cheque batch from totals
    # alone when the book does not identify cheque receipts.
    if l_payment_method:
        cheque_by_day: dict[tuple[str, str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
        for li, lr in pending_l:
            if li in grouped_left or "cheque" not in str(lr.get(l_payment_method) or "").lower():
                continue
            if sign_of(signed(lr, "left")) <= 0:
                continue
            day = date_value(lr, l_date)
            if day:
                cheque_by_day[(day, account_key(lr, l_account) if multi_account_scope else "")].append((li, lr))
        for (day, account), litems in cheque_by_day.items():
            if len(litems) < 2 or any(i in grouped_left for i, _ in litems):
                continue
            target = round(sum(signed(row, "left") or 0.0 for _, row in litems) * 100)
            candidates = []
            for ri, rr in pending_r:
                amount = signed(rr, "right")
                if ri in grouped_right or amount is None or amount <= 0:
                    continue
                if multi_account_scope and account_key(rr, r_account) != account:
                    continue
                try:
                    gap = abs((datetime.strptime(date_value(rr, r_date), "%Y-%m-%d")-
                               datetime.strptime(day, "%Y-%m-%d")).days)
                except ValueError:
                    continue
                if gap <= 1 and round(amount * 100) == target:
                    candidates.append((ri, rr))
            if len(candidates) == 1:
                append_bulk(day, litems, candidates, "cheque receipt batch; exact total, allocation review")

    # Repeated voucher rows often form one book total against one statement line.
    l_voucher=choose(left_records,None,(("voucher","document_no","document_number","journal_no"),))
    if l_voucher:
        all_voucher_rows:dict[tuple[str,int,str],list[tuple[int,dict[str,Any]]]]=defaultdict(list)
        for li,lr in left_all:
            voucher=str(lr.get(l_voucher) or "").strip()
            if not voucher: continue
            la=signed(lr,"left")
            if la is not None: all_voucher_rows[(voucher,sign_of(la),account_key(lr,l_account) if multi_account_scope else "")].append((li,lr))
        for (voucher,direction,_),allrows in all_voucher_rows.items():
            if len(allrows)<2 or any(i in used_left for i,_ in allrows): continue
            if any(i in grouped_left for i,_ in allrows): continue
            cents=round(sum(abs(signed(r,"left") or 0) for _,r in allrows)*100)
            candidate_banks=[]
            for ri,rr in pending_r:
                ra=signed(rr,"right")
                if ri in grouped_right or sign_of(ra)!=direction or ra is None or round(abs(ra)*100)!=cents: continue
                if not all(same_account(lr,rr) and (day_gap(lr,rr,True) or 0)<=max(window,3) for _,lr in allrows): continue
                candidate_banks.append((ri,rr))
            if len(candidate_banks)==1:
                append_bulk(date_value(candidate_banks[0][1],r_date),allrows,candidate_banks,
                            f"voucher {voucher} total; unique exact statement amount")

    # Several statement lines (often one bulk batch) against a unique subset of book entries.
    bank_groups: dict[tuple[str,int,str,str],list[tuple[int,dict[str,Any]]]]=defaultdict(list)
    for ri,rr in pending_r:
        rd=date_value(rr,r_date); amt=signed(rr,"right"); direction=sign_of(amt)
        if not rd or not direction or amt is None: continue
        narr=re.sub(r"[^a-z0-9]","",str(rr.get(r_narr) or "").lower())
        bank_groups[(rd,direction,narr[:5],account_key(rr,r_account) if multi_account_scope else "")].append((ri,rr))
    ordered_bank_groups=sorted(bank_groups.values(),key=len,reverse=True)
    for ritems0 in ordered_bank_groups:
        ritems=[(i,r) for i,r in ritems0 if i not in grouped_right]
        if len(ritems)<2: continue
        day=date_value(ritems[0][1],r_date); target=round(sum(abs(signed(r,"right") or 0) for _,r in ritems)*100)
        direction=sign_of(signed(ritems[0][1],"right"))
        cand=[]
        for li,lr in pending_l:
            la=signed(lr,"left"); gap=day_gap(lr,ritems[0][1],True)
            if li in grouped_left or sign_of(la)!=direction or la is None or gap is None or not same_account(lr,ritems[0][1]): continue
            shared_reference=bool(l_tokens.get(li,set()) & r_tokens.get(ritems[0][0],set()))
            date_ok=gap<=max(window,3) or (shared_reference and gap<=max(0,int(reference_window_days)))
            if not date_ok: continue
            cents=round(abs(la)*100)
            if cents<=target: cand.append((li,lr,cents,gap))
        cand.sort(key=lambda x:(x[3],-x[2])); cand=cand[:40]
        subset=_unique_subset([(i,r,c) for i,r,c,_ in cand],target,max_items=max_combo)
        if subset:
            litems=[(i,r) for i,r,_ in subset]
            append_bulk(day,litems,ritems,"statement batch to book entries; unique exact subset")

    # One bank posting split across several book rows (within one day by default).
    for ri,rr in sorted(pending_r,key=lambda x:abs(signed(x[1],"right") or 0),reverse=True):
        if ri in grouped_right: continue
        ra=signed(rr,"right"); rd=date_value(rr,r_date); direction=sign_of(ra)
        if ra is None or not rd or not direction: continue
        target=round(abs(ra)*100); cand=[]
        for li,lr in pending_l:
            la=signed(lr,"left"); gap=day_gap(lr,rr,True)
            if li in grouped_left or sign_of(la)!=direction or la is None or gap is None or not same_account(lr,rr): continue
            shared_reference=bool(l_tokens.get(li,set()) & r_tokens.get(ri,set()))
            date_ok=gap<=max(window,3) or (shared_reference and gap<=max(0,int(reference_window_days))) or (abs(ra)>=1_000_000 and gap<=60)
            if not date_ok: continue
            cents=round(abs(la)*100)
            if cents<=target: cand.append((li,lr,cents,gap))
        cand.sort(key=lambda x:(x[3],-x[2])); cand=cand[:40]
        subset=_unique_subset([(i,r,c) for i,r,c,_ in cand],target,max_items=max_combo)
        if subset and (abs(ra)<1_000_000 or any(g<=3 for i,_,_,g in cand if i in {x[0] for x in subset})):
            append_bulk(rd,[(i,r) for i,r,_ in subset],[(ri,rr)],"one statement line split across book entries; unique exact subset")

    rem_left=[(i,r) for i,r in rem_left if i not in grouped_left]
    rem_right=[(i,r) for i,r in rem_right if i not in grouped_right]

    # Batch-level reconciliation: a single book posting may summarize many
    # statement lines. Report only an exact, same-date group total and retain
    # every source row in the workpaper; this is not represented as 1:1 matching.
    left_by_date: dict[tuple[str,str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    right_by_date: dict[tuple[str,str], list[tuple[int, dict[str, Any]]]] = defaultdict(list)
    for idx, row in rem_left: left_by_date[(date_value(row, l_date),account_key(row,l_account) if multi_account_scope else "")].append((idx, row))
    for idx, row in rem_right: right_by_date[(date_value(row, r_date),account_key(row,r_account) if multi_account_scope else "")].append((idx, row))
    for group_key in (sorted(set(left_by_date) & set(right_by_date)) if allow_grouped_date_totals else []):
        day=group_key[0]
        lrows, rrows = left_by_date[group_key], right_by_date[group_key]
        if not day or (len(lrows) == 1 and len(rrows) == 1):
            continue
        lsum = round(sum(signed(row, "left") or 0.0 for _, row in lrows), 2)
        rsum = round(sum(signed(row, "right") or 0.0 for _, row in rrows), 2)
        lcredit=round(sum(max(0.0,signed(row,"left") or 0.0) for _,row in lrows),2)
        rcredit=round(sum(max(0.0,signed(row,"right") or 0.0) for _,row in rrows),2)
        ldebit=round(sum(min(0.0,signed(row,"left") or 0.0) for _,row in lrows),2)
        rdebit=round(sum(min(0.0,signed(row,"right") or 0.0) for _,row in rrows),2)
        if abs(lcredit-rcredit) <= tolerance and abs(ldebit-rdebit) <= tolerance:
            grouped_matches.append({"date":day,"category":"Grouped Date Total Matched — transaction allocation review","method":"same-date debit and credit totals",
                "left_count":len(lrows),"right_count":len(rrows),"left_total":lsum,"right_total":rsum,
                "variance":round(lsum-rsum,2),"left_records":[r for _,r in lrows],"right_records":[r for _,r in rrows]})
            grouped_left.update(i for i,_ in lrows); grouped_right.update(i for i,_ in rrows)

    # Explicitly net a bank reversal/returned payment only when the narration
    # identifies a return and the opposite movement has a unique amount/date pair.
    reject_re = re.compile(r"\b(?:reject(?:ed|ion)?|revers(?:al|ed)?|return(?:ed)?|refund(?:ed)?)\b", re.I)
    def same_side_account(a:dict[str,Any],b:dict[str,Any],field:str|None) -> bool:
        if not multi_account_scope: return True
        ka,kb=account_key(a,field),account_key(b,field)
        return bool(ka and kb and ka==kb)
    for ci, credit in rem_right:
        if ci in grouped_right or sign_of(signed(credit,"right")) <= 0 or not reject_re.search(str(credit.get(r_narr) or "")):
            continue
        candidates=[]
        for di, debit in rem_right:
            if di in grouped_right or sign_of(signed(debit,"right")) >= 0 or not same_side_account(credit,debit,r_account):
                continue
            try:
                gap=(datetime.strptime(date_value(credit,r_date),"%Y-%m-%d")-
                     datetime.strptime(date_value(debit,r_date),"%Y-%m-%d")).days
            except ValueError: continue
            if 0 <= gap <= 7 and abs(abs(signed(credit,"right") or 0)-abs(signed(debit,"right") or 0))<=tolerance:
                candidates.append((di,debit))
        if len(candidates)==1:
            di,debit=candidates[0]
            append_bulk(date_value(credit,r_date),[],[ (di,debit),(ci,credit) ],
                        "bank debit and identified return/reversal cancel; confirm bank evidence")

    # Partial returns: a rejected bank debit less one or more explicit return
    # credits may equal the net book payment. Accept only a unique book line and
    # a unique return-credit subset; everything else stays available for review.
    for di,debit in rem_right:
        if di in grouped_right or sign_of(signed(debit,"right"))>=0: continue
        debit_amt=abs(signed(debit,"right") or 0.0)
        eligible=[]
        for ci,credit in rem_right:
            if ci==di or ci in grouped_right or sign_of(signed(credit,"right"))<=0: continue
            if not reject_re.search(str(credit.get(r_narr) or "")) or not same_side_account(debit,credit,r_account): continue
            try:gap=(datetime.strptime(date_value(credit,r_date),"%Y-%m-%d")-datetime.strptime(date_value(debit,r_date),"%Y-%m-%d")).days
            except ValueError:continue
            if 0<=gap<=7 and abs(signed(credit,"right") or 0.0)<debit_amt: eligible.append((ci,credit,round(abs(signed(credit,"right") or 0.0)*100)))
        if not eligible: continue
        candidates=[]
        for li,book_row in rem_left:
            if li in grouped_left or sign_of(signed(book_row,"left"))>=0 or not same_account(book_row,debit): continue
            gap=day_gap(book_row,debit,True)
            if gap is None or gap>1: continue
            net_cents=round(abs(signed(book_row,"left") or 0.0)*100)
            refund_cents=round(debit_amt*100)-net_cents
            if refund_cents<=0: continue
            refund=_unique_subset(eligible,refund_cents,max_items=max_combo,min_items=1)
            if refund:
                candidates.append((li,book_row,refund))
        if len(candidates)==1:
            li,book_row,refund=candidates[0]
            append_bulk(date_value(debit,r_date),[(li,book_row)],[(di,debit)]+[(ci,cr) for ci,cr,_ in refund],
                        "net book payment agrees to bank debit less uniquely identified return credits")

    # A debit/credit pair in the books with the same party and amount is shown
    # as a book reversal, not left as two unexplained cash differences.
    def norm_party(row:dict[str,Any]) -> str:
        return re.sub(r"[^a-z0-9]","",str(row.get(l_party_col) or "").lower()) if l_party_col else ""
    def party_pair(lr:dict[str,Any],rr:dict[str,Any]) -> bool:
        a,b=norm_party(lr),norm_party(rr)
        if a and b and (a==b or SequenceMatcher(None,a,b).ratio()>=0.88): return True
        return bool(token_set(lr,l_ref,l_narr)&token_set(rr,r_ref,r_narr))
    reversal_left_candidates=[]
    for ai,first in rem_left:
        if ai in grouped_left: continue
        for bi,second in rem_left:
            if bi<=ai or bi in grouped_left: continue
            if sign_of(signed(first,"left"))*sign_of(signed(second,"left"))!=-1: continue
            if abs(abs(signed(first,"left") or 0)-abs(signed(second,"left") or 0))>tolerance: continue
            try: gap=abs((datetime.strptime(date_value(first,l_date),"%Y-%m-%d")-datetime.strptime(date_value(second,l_date),"%Y-%m-%d")).days)
            except ValueError: continue
            if gap<=120 and party_pair(first,second) and same_side_account(first,second,l_account):
                reversal_left_candidates.append((ai,first,bi,second,gap))
    left_rev_counts=Counter(i for i,_,_,_,_ in reversal_left_candidates)+Counter(i for _,_,i,_,_ in reversal_left_candidates)
    for ai,first,bi,second,gap in reversal_left_candidates:
        if left_rev_counts[ai]!=1 or left_rev_counts[bi]!=1 or ai in grouped_left or bi in grouped_left: continue
        day=date_value(first,l_date)
        append_bulk(day,[(ai,first),(bi,second)],[],"opposite book entries cancel by amount and party; review reversal support")

    rem_left = [(i,r) for i,r in rem_left if i not in grouped_left]
    rem_right = [(i,r) for i,r in rem_right if i not in grouped_right]

    # Surface exact aggregate totals on nearby dates as review questions only.
    left_days = {d: rows for d,rows in left_by_date.items() if any(i not in grouped_left for i,_ in rows)}
    right_days = {d: rows for d,rows in right_by_date.items() if any(i not in grouped_right for i,_ in rows)}
    shifted_group_queries = []
    for lkey, lrows in left_days.items():
        ld=lkey[0]
        lrows=[(i,r) for i,r in lrows if i not in grouped_left]
        if not lrows: continue
        lsum=round(sum(signed(r,"left") or 0.0 for _,r in lrows),2)
        for rkey, rrows in right_days.items():
            rd=rkey[0]
            if multi_account_scope and lkey[1]!=rkey[1]: continue
            rrows=[(i,r) for i,r in rrows if i not in grouped_right]
            if not rrows: continue
            # A single row on each side belongs to one-to-one matching. Letting
            # it enter this shifted-date aggregate pass duplicates the same
            # amount-only review candidate and inflates its confidence.
            if len(lrows) == 1 and len(rrows) == 1: continue
            try: gap=abs((datetime.strptime(ld,"%Y-%m-%d")-datetime.strptime(rd,"%Y-%m-%d")).days)
            except ValueError: continue
            if not 0 < gap <= 3: continue
            rsum=round(sum(signed(r,"right") or 0.0 for _,r in rrows),2)
            lcredit=sum(max(0.0,signed(r,"left") or 0.0) for _,r in lrows); rcredit=sum(max(0.0,signed(r,"right") or 0.0) for _,r in rrows)
            ldebit=sum(min(0.0,signed(r,"left") or 0.0) for _,r in lrows); rdebit=sum(min(0.0,signed(r,"right") or 0.0) for _,r in rrows)
            if abs(lcredit-rcredit) <= tolerance and abs(ldebit-rdebit) <= tolerance:
                shifted_group_queries.append({"left_row_number":None,"right_row_number":None,
                    "status":"REVIEW_REQUIRED","confidence":0.85,"criteria":["grouped amount total","nearby dates"],
                    "matching_combinations":["grouped amount total + date window"],"left_date":ld,"right_date":rd,
                    "left_amount":lsum,"right_amount":rsum,"amount_variance":round(lsum-rsum,2),
                    "narration_similarity":None,"left_narration":f"{len(lrows)} book rows aggregate",
                    "right_narration":f"{len(rrows)} bank rows aggregate",
                    "left":{"source_rows":[r.get("source_row",i) for i,r in lrows]},
                    "right":{"source_rows":[r.get("source_row",i) for i,r in rrows]}})
    left_group_query_counts = Counter(q["left_date"] for q in shifted_group_queries)
    right_group_query_counts = Counter(q["right_date"] for q in shifted_group_queries)
    for q in shifted_group_queries:
        if left_group_query_counts[q["left_date"]] > 1 or right_group_query_counts[q["right_date"]] > 1:
            q["status"] = "AMBIGUOUS_REVIEW"

    queries = _verification_candidates(rem_left, rem_right, l_ref=l_ref, r_ref=r_ref, l_date=l_date, r_date=r_date,
        l_amount=(l_net,l_pos,l_neg,l_type,False,l_indicator,left_debit_is_incoming),
        r_amount=(r_net,r_pos,r_neg,None,True,None,True),
        l_narration=l_party_col or l_narr, r_narration=r_narr, tolerance=tolerance)
    queries.extend(shifted_group_queries)
    for match in pass2 + pass3:
        if not match.get("confirmation_required") and match.get("category") != "Reference Mismatch":
            continue
        lr, rr = match["left"], match["right"]
        queries.append({"left_row_number":lr.get("source_row", lr.get("__source_row__")),
            "right_row_number":rr.get("source_row", rr.get("__source_row__")),
            "status":"REVIEW_REQUIRED","confidence":0.85 if match.get("corroborated", not match.get("confirmation_required")) else 0.65,
            "criteria":["amount", "date"] + (["reference/narration corroboration"] if match.get("corroborated") else ["amount only; no corroborating key"]),
            "matching_combinations":[match.get("match_type", "date and amount")],
            "left_date":match.get("left_date", date_value(lr,l_date)),
            "right_date":match.get("right_date", date_value(rr,r_date)),
            "left_amount":match.get("left_amount"),"right_amount":match.get("right_amount"),
            "amount_variance":match.get("variance"),"narration_similarity":None,
            "left_narration":str(lr.get(l_narr) or lr.get(l_ref) or ""),
            "right_narration":str(rr.get(r_narr) or rr.get(r_ref) or ""),"left":lr,"right":rr})
    amount_mismatches = [m for m in pass1 if m["category"] == "Amount Mismatch"]
    date_mismatches = [m for m in pass1 if m["category"] == "Date Mismatch"]
    reference_mismatches = [m for m in pass2 if m["category"] == "Reference Mismatch"]
    for exception in amount_mismatches + date_mismatches + reference_mismatches:
        lr, rr = exception["left"], exception["right"]
        ld, rd = date_value(lr, l_date), date_value(rr, r_date)
        queries.append({"left_row_number":lr.get("source_row"),"right_row_number":rr.get("source_row"),
            "status":"REVIEW_REQUIRED","confidence":0.99,
            "criteria":["unique reference", "amount" if exception["category"]=="Date Mismatch" else "date"],
            "matching_combinations":["unique reference + date/amount exception"],"left_date":ld,"right_date":rd,
            "left_amount":exception["left_amount"],"right_amount":exception["right_amount"],
            "amount_variance":exception["variance"],"narration_similarity":None,
            "left_narration":str(lr.get(l_narr) or lr.get(l_ref) or ""),
            "right_narration":str(rr.get(r_narr) or rr.get(r_ref) or ""),"left":lr,"right":rr})

    def control_balances(rows: list[dict[str, Any]]) -> dict[str, float | None]:
        found: dict[str, float | None] = {"opening": None, "closing": None}
        for row in rows:
            text = " ".join(str(v or "").lower() for v in row.values())
            label = "opening" if ("opening" in text or "brought forward" in text) else ("closing" if "closing" in text else None)
            if not label:
                continue
            # Control rows are laid out differently across ERP exports: some put
            # opening/closing amounts in a running-balance field, others in a
            # transaction/accounting amount field. Prefer an explicit balance,
            # then fall back to any monetary field on the labelled control row.
            balance_cols = [c for c in row if "balance" in c.lower() or "corrected_bank_amount" in c.lower()]
            amount_cols = [c for c in row if any(term in c.lower() for term in ("amount", "debit", "credit", "withdraw", "deposit"))]
            candidates = balance_cols + [c for c in amount_cols if c not in balance_cols]
            value = next((parse_currency_or_number(row.get(c)) for c in candidates if parse_currency_or_number(row.get(c)) is not None), None)
            if value is not None:
                found[label] = round(value, 2)
        return found

    l_controls, r_controls = control_balances(left_records), control_balances(right_records)
    l_total = round(sum(signed(row, "left") or 0.0 for _, row in left_all), 2)
    r_total = round(sum(signed(row, "right") or 0.0 for _, row in right_all), 2)
    l_credits = round(sum(max(0.0, signed(row, "left") or 0.0) for _, row in left_all), 2)
    l_debits = round(abs(sum(min(0.0, signed(row, "left") or 0.0) for _, row in left_all)), 2)
    r_credits = round(sum(max(0.0, signed(row, "right") or 0.0) for _, row in right_all), 2)
    r_debits = round(abs(sum(min(0.0, signed(row, "right") or 0.0) for _, row in right_all)), 2)
    r_balance_col=choose(right_records,None,(("running_balance","balance"),))
    balance_failures=[]; balance_tested=0; max_balance_variance=0.0
    previous=r_controls["opening"]
    for _,row in sorted(right_all,key=lambda x:(x[1].get("source_row",x[1].get("__source_row__",x[0])))):
        observed=parse_currency_or_number(row.get(r_balance_col)) if r_balance_col else None
        movement=signed(row,"right")
        if observed is None or movement is None: continue
        if previous is not None:
            expected=round(previous+movement,2); variance=round(observed-expected,2); balance_tested+=1
            max_balance_variance=max(max_balance_variance,abs(variance))
            if abs(variance)>tolerance:
                balance_failures.append({"source_row":row.get("source_row",row.get("__source_row__")),"date":date_value(row,r_date),
                    "expected_balance":expected,"observed_balance":observed,"variance":variance,"record":row})
        previous=observed
    views = None
    if expose_views:
        chq_columns = [c for c in (left_records[0] if left_records else {}) if re.search(r"cheque|chq", str(c), re.I) and not re.search(r"method|mode|type|status|date|bank", str(c), re.I)]
        vch_columns = [c for c in (left_records[0] if left_records else {}) if re.search(r"voucher|vch", str(c), re.I)]

        def view(row: dict[str, Any], side: str) -> dict[str, Any]:
            left = side == "left"
            narration = str(row.get(l_narr if left else r_narr) or "") if (l_narr if left else r_narr) else ""
            ref_field = l_ref if left else r_ref
            out = {"row": row, "source_row": row.get("source_row", row.get("__source_row__")), "date": date_value(row, l_date if left else r_date),
                   "amount": signed(row, side), "narration": narration, "ref": str(row.get(ref_field) or "") if ref_field else ""}
            if left:
                out["party"] = str(row.get(l_party_col) or "") if l_party_col else narration
                out["cheque"] = next((re.sub(r"\D", "", str(row.get(c))) for c in chq_columns if re.sub(r"\D", "", str(row.get(c) or ""))), "")
                out["voucher"] = next((str(row.get(c)) for c in vch_columns if row.get(c) not in (None, "")), "")
            return out
        left_dates = [date_value(r, l_date) for _, r in left_all]
        right_dates = [date_value(r, r_date) for _, r in right_all]
        grouped_views = {id(r): view(r, side) for g in grouped_matches for side, key in (("left", "left_records"), ("right", "right_records")) for r in g.get(key, [])}
        views = {"left": [view(r, "left") for _, r in rem_left], "right": [view(r, "right") for _, r in rem_right], "grouped": grouped_views,
                 "period": {"left": [min(left_dates, default=""), max(left_dates, default="")],
                            "right": [min(right_dates, default=""), max(right_dates, default="")]}}
    return {
        "columns_used":{"left":{"ref":l_ref,"date":l_date,"amount":l_net or f"{l_pos}-{l_neg}","positive":l_pos,"negative":l_neg,"narration":l_narr,"transaction_type":l_type,"indicator":l_indicator},
                        "right":{"ref":r_ref,"date":r_date,"amount":r_net or f"{r_pos}-{r_neg}","positive":r_pos,"negative":r_neg,"narration":r_narr}},
        "summary":{"total_left":len(left_all),"total_right":len(right_all),"input_left":len(left_records),"input_right":len(right_records),
                   "excluded_left":len(left_records)-len(left_all),"excluded_right":len(right_records)-len(right_all),
                   "matched_by_reference":len(pass1),"reference_exact_matches":sum(m["category"]=="Reference Matched" for m in pass1),
                   "amount_mismatches":len(amount_mismatches),"date_mismatches":len(date_mismatches),
                   "matched_by_date_and_amount":len(pass2),"reference_mismatches":len(reference_mismatches),"matched_by_amount_only":len(pass3),
                   "amount_only_candidate_pairs":sum(1 for m in pass3 if not m.get("corroborated")),
                   "review_candidate_pairs":len(queries),"grouped_date_total_matches":len(grouped_matches),
                   "grouped_left_rows":sum(x["left_count"] for x in grouped_matches),
                   "grouped_right_rows":sum(x["right_count"] for x in grouped_matches),
                   "unmatched_left":len(rem_left),"unmatched_right":len(rem_right),
                   "left_signed_total":l_total,"right_signed_total":r_total,"signed_total_variance":round(l_total-r_total,2),
                   "left_credit_total":l_credits,"left_debit_total":l_debits,
                   "right_credit_total":r_credits,"right_debit_total":r_debits,
                   "left_opening_balance":l_controls["opening"],"right_opening_balance":r_controls["opening"],
                   "opening_balance_variance":round(l_controls["opening"]-r_controls["opening"],2) if l_controls["opening"] is not None and r_controls["opening"] is not None else None,
                   "left_closing_balance":l_controls["closing"],"right_closing_balance":r_controls["closing"],
                   "closing_balance_variance":round(l_controls["closing"]-r_controls["closing"],2) if l_controls["closing"] is not None and r_controls["closing"] is not None else None,
                   "bank_balance_rows_tested":balance_tested,"bank_balance_failures":len(balance_failures),
                   "bank_balance_max_variance":round(max_balance_variance,2),"accounts_partitioned":multi_account_scope},
        "pass1_reference_matches":pass1,"pass2_date_amount_matches":pass2,"pass3_amount_only_matches":pass3,
        "grouped_matches":grouped_matches,
        "matching_parameters":{"amount_tolerance":tolerance,"date_window_days":window,
            "reference_window_days":max(0,int(reference_window_days)),"max_combination_size":max_combo,
            "left_debit_is_incoming":bool(left_debit_is_incoming),"multi_account_scope":multi_account_scope,
            "allow_grouped_date_totals":bool(allow_grouped_date_totals),"case_insensitive_ref":bool(case_insensitive_ref),
            "allow_unconfirmed_date_amount":bool(allow_unconfirmed_date_amount),
            "left_debit_field":left_debit_field,
            "left_credit_field":left_credit_field,
            "right_debit_field":right_debit_field,"right_credit_field":right_credit_field,
            "left_amount_field":l_net or (f"{l_pos}-{l_neg}" if l_pos or l_neg else None),
            "right_amount_field":r_net or (f"{r_pos}-{r_neg}" if r_pos or r_neg else None)},
        "bank_balance_check":{"balance_field":r_balance_col,"rows_tested":balance_tested,
            "failure_count":len(balance_failures),"max_abs_variance":round(max_balance_variance,2),"failures":balance_failures},
        "amount_mismatches":amount_mismatches,"date_mismatches":date_mismatches,"reference_mismatches":reference_mismatches,
        "verification_candidates":queries,"unmatched_left":[r for _,r in rem_left],"unmatched_right":[r for _,r in rem_right],
        **({"engine_views": views} if views is not None else {}),
    }

def custom_reconcile(
    left_records: list[dict[str, Any]],
    right_records: list[dict[str, Any]],
    rules: list[dict[str, Any]],
    left_amount_field: str | None = None,
    right_amount_field: str | None = None,
) -> dict[str, Any]:
    """Flexible rule-driven reconciliation for any custom matching workflow.

    Each rule in `rules` is a dict:
      - name: str (e.g. "PO Number Match", "Vendor + Amount within $5")
      - left_keys: list[str]
      - right_keys: list[str]
      - amount_tolerance: float (optional, if set also checks amount difference <= tolerance)
    """
    l_amt = left_amount_field or (
        next((c for c in left_records[0].keys() if any(t in c.lower() for t in ("amount", "total", "debit", "balance"))), None)
        if left_records
        else None
    )
    r_amt = right_amount_field or (
        next((c for c in right_records[0].keys() if any(t in c.lower() for t in ("amount", "total", "debit", "balance"))), None)
        if right_records
        else None
    )

    def _amt(row: dict[str, Any], col: str | None) -> float:
        return round(parse_currency_or_number(row.get(col)) or 0.0, 2) if col else 0.0

    rem_left = list(enumerate(left_records))
    rem_right = list(enumerate(right_records))
    rule_results: dict[str, list[dict[str, Any]]] = {}
    all_matched: list[dict[str, Any]] = []

    for rule in rules:
        r_name = str(rule.get("name", "Custom Rule"))
        l_keys = [str(k) for k in rule.get("left_keys", [])]
        r_keys = [str(k) for k in rule.get("right_keys", l_keys)]
        tol = rule.get("amount_tolerance")

        matched_here: list[dict[str, Any]] = []
        used_r: set[int] = set()
        next_left: list[tuple[int, dict[str, Any]]] = []

        for l_idx, l_row in rem_left:
            lk_val = tuple(str(l_row.get(k, "")).strip().lower() for k in l_keys)
            la = _amt(l_row, l_amt)
            hit = None
            for r_idx, r_row in rem_right:
                if r_idx in used_r:
                    continue
                rk_val = tuple(str(r_row.get(k, "")).strip().lower() for k in r_keys)
                if l_keys and lk_val != rk_val:
                    continue
                ra = _amt(r_row, r_amt)
                if tol is not None and abs(la - ra) > float(tol):
                    continue
                hit = (r_idx, r_row, ra)
                break
            if hit:
                r_idx, r_row, ra = hit
                used_r.add(r_idx)
                entry = {
                    "match_type": r_name,
                    "category": r_name,
                    "left_amount": la,
                    "right_amount": ra,
                    "variance": round(la - ra, 2),
                    "left": l_row,
                    "right": r_row,
                }
                matched_here.append(entry)
                all_matched.append(entry)
            else:
                next_left.append((l_idx, l_row))

        rem_left = next_left
        rem_right = [(i, r) for i, r in rem_right if i not in used_r]
        rule_results[r_name] = matched_here

    return {
        "columns_used": {"left": {"amount": l_amt}, "right": {"amount": r_amt}},
        "summary": {
            "total_left": len(left_records),
            "total_right": len(right_records),
            "rule_counts": {k: len(v) for k, v in rule_results.items()},
            "unmatched_left": len(rem_left),
            "unmatched_right": len(rem_right),
        },
        "pass1_reference_matches": all_matched,
        "pass2_date_amount_matches": [],
        "pass3_amount_only_matches": [],
        "unmatched_left": [r for _, r in rem_left],
        "unmatched_right": [r for _, r in rem_right],
    }


def audit_sample(
    records: list[dict[str, Any]],
    method: str = "monetary_unit",
    sample_size: int = 5,
    amount_field: str = "amount",
    seed: int = 42,
) -> dict[str, Any]:
    """Select an audit sample using random or monetary-unit (probability-proportional-to-size) sampling."""
    if not records:
        return {"method": method, "sample_size": 0, "sample": []}

    rng = random.Random(seed)
    n = min(sample_size, len(records))

    if method == "random":
        chosen = rng.sample(records, n)
    elif method == "monetary_unit":
        weights = [max(0.01, abs(parse_currency_or_number(r.get(amount_field)) or 0.01)) for r in records]
        # Weighted sampling without replacement
        pool = list(zip(records, weights))
        chosen = []
        for _ in range(n):
            total_w = sum(w for _, w in pool)
            pick = rng.uniform(0, total_w)
            upto = 0.0
            for idx, (rec, w) in enumerate(pool):
                upto += w
                if upto >= pick:
                    chosen.append(rec)
                    pool.pop(idx)
                    break
    else:
        return {"error": f"Unknown sampling method: {method}. Use 'random' or 'monetary_unit'."}

    return {
        "method": method,
        "population_size": len(records),
        "sample_size": len(chosen),
        "seed": seed,
        "sample": chosen,
    }
