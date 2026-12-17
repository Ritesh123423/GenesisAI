"""Anomaly and exception detection with disclosed methods.

Every flag says what kind of finding it is and how it was found:

  statistical_anomaly   unusual compared with the rest of the data
  rule_based_exception  breaks a stated rule (gap in a sequence, weekend date, ...)
  data_quality_issue    looks like an entry or format problem
  potential_indicator   a pattern that merits a question, nothing more

None of these says anything about intent. They are prompts for review, never
conclusions, and none uses the word fraud.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify
from audit_agent.tools.analyzer import _benford_test

FLAG_CAP = 100
MAX_AMOUNT_COLUMNS = 4
MIN_FOR_STATS = 30
CLASSES = ("statistical_anomaly", "rule_based_exception", "data_quality_issue", "potential_indicator")


def _roles(entry: dict[str, Any]) -> set[str]:
    return {r["role"] for r in entry["roles"]}


def detect(store: DatasetStore, dataset: dict[str, Any], profile: dict[str, Any], *, amount_column: str | None = None,
           date_column: str | None = None, threshold: float | None = None, id_column: str | None = None) -> dict[str, Any]:
    cols = {c["name"]: c for c in profile["columns"]}
    amounts = [amount_column] if amount_column else [c["name"] for c in profile["columns"] if "amount" in _roles(c)][:MAX_AMOUNT_COLUMNS]
    dates = date_column or next((c["name"] for c in profile["columns"] if "date" in _roles(c) and c["inferred_type"] == "date"), None)
    ids = id_column or next((c["name"] for c in profile["columns"] if "identifier" in _roles(c)), None)
    for name in [*amounts, dates, ids]:
        if name and name not in cols:
            raise ValueError(f"There is no column named '{name}'.")
    names = list(cols)
    a_idx = [names.index(a) for a in amounts]
    d_idx = names.index(dates) if dates else None
    i_idx = names.index(ids) if ids else None
    needed = sorted({*a_idx, *( [d_idx] if d_idx is not None else []), *([i_idx] if i_idx is not None else [])})
    pos = {c: n for n, c in enumerate(needed)}

    series: dict[int, list[tuple[float, int]]] = {a: [] for a in a_idx}
    by_month: dict[int, dict[str, Decimal]] = {a: defaultdict(Decimal) for a in a_idx}
    weekend: list[tuple[int, str]] = []
    future: list[tuple[int, str]] = []
    id_numbers: list[tuple[int, int]] = []
    keyed: dict[tuple[Any, ...], list[int]] = defaultdict(list)
    today = date.today()
    for number, values in store.iter_rows(dataset["id"], needed):
        day = None
        if d_idx is not None:
            kind, parsed = classify(values[pos[d_idx]])
            if kind == "date":
                day = parsed
                if parsed.weekday() >= 5 and len(weekend) < 5000:
                    weekend.append((number, parsed.isoformat()))
                if parsed > today and len(future) < 1000:
                    future.append((number, parsed.isoformat()))
        if i_idx is not None:
            text = str(values[pos[i_idx]] or "")
            tail = re.search(r"(\d+)\s*$", text)
            if tail:
                id_numbers.append((int(tail.group(1)), number))
        for a in a_idx:
            kind, parsed = classify(values[pos[a]])
            if kind in NUMERIC_KINDS:
                series[a].append((float(parsed), number))
                if day:
                    by_month[a][day.strftime("%Y-%m")] += parsed
        if a_idx and d_idx is not None and day:
            first = classify(values[pos[a_idx[0]]])
            if first[0] in NUMERIC_KINDS:
                keyed[(first[1], day.isoformat())].append(number)

    flags: list[dict[str, Any]] = []
    methods: list[dict[str, Any]] = []

    def flag(kind: str, method: str, column: str | None, rows: list[int], detail: str, **extra: Any) -> None:
        flags.append({"class": kind, "method": method, "column": column, "count": len(rows), "rows": rows[:FLAG_CAP],
                      "rows_truncated": len(rows) > FLAG_CAP, "detail": detail, **extra})

    for a in a_idx:
        name = names[a]
        points = series[a]
        values = [v for v, _ in points]
        n = len(values)
        if n < MIN_FOR_STATS:
            methods.append({"method": "iqr_and_modified_z", "column": name, "applied": False,
                            "reason": f"Only {n} numeric values; outlier tests need at least {MIN_FOR_STATS}."})
        else:
            ordered = sorted(values)
            q = statistics.quantiles(ordered, n=4, method="inclusive")
            iqr = q[2] - q[0]
            low, high = q[0] - 1.5 * iqr, q[2] + 1.5 * iqr
            median = statistics.median(values)
            mad = statistics.median(abs(v - median) for v in values)
            stdev = statistics.pstdev(values)
            skew = (sum((v - statistics.fmean(values)) ** 3 for v in values) / n) / (stdev ** 3) if stdev else 0.0
            hit = [(v, r) for v, r in points if (iqr and (v < low or v > high)) and (not mad or 0.6745 * abs(v - median) / mad > 3.5)]
            methods.append({"method": "iqr_and_modified_z", "column": name, "applied": True, "parameters":
                            {"iqr_fences": [low, high], "modified_z_threshold": 3.5, "n": n},
                            "caveat": "Strongly skewed data produces many ordinary large values." if abs(skew) > 2 else None})
            if hit:
                hit.sort(key=lambda p: -abs(p[0] - median))
                flag("statistical_anomaly", "iqr_and_modified_z", name, [r for _, r in hit],
                     f"{len(hit)} value(s) lie outside {low:,.2f} to {high:,.2f} and score above 3.5 on the modified z-test.",
                     examples=[{"row": r, "value": v} for v, r in hit[:5]],
                     caveats=["Unusual is not wrong; check the source document."] + (["The data is strongly skewed, so large values may be normal."] if abs(skew) > 2 else []))
        if n >= 100:
            benford = _benford_test([v for v in values])
            methods.append({"method": "benford_first_digit", "column": name, "applied": benford.get("applicable", False)})
            if benford.get("applicable") and benford.get("significant_deviation"):
                flag("potential_indicator", "benford_first_digit", name, [],
                     "The leading digits differ from the Benford pattern more than chance would suggest.",
                     caveats=["Many legitimate datasets do not follow Benford (fixed prices, capped amounts, small ranges).",
                              "This describes the column, not individual records."], result=benford)
        rounds = [r for v, r in points if v and v % 1000 == 0]
        if n >= MIN_FOR_STATS and len(rounds) / n >= 0.3:
            flag("potential_indicator", "round_amounts", name, rounds,
                 f"{len(rounds)} of {n} amounts ({100 * len(rounds) / n:.0f}%) are exact multiples of 1,000.",
                 caveats=["Round amounts are common for fixed fees, grants and estimates."])
        if threshold is not None:
            near = [r for v, r in points if threshold * 0.95 <= v < threshold]
            if near:
                flag("rule_based_exception", "just_below_threshold", name, near,
                     f"{len(near)} amount(s) fall within 5% below the stated threshold of {threshold:,.2f}.",
                     caveats=["The threshold was supplied in the request; nothing is implied about why amounts sit near it."])
        months = by_month[a]
        if len(months) >= 12:
            totals = [float(v) for v in months.values()]
            median = statistics.median(totals)
            mad = statistics.median(abs(t - median) for t in totals)
            odd = [(m, float(t)) for m, t in months.items() if mad and 0.6745 * abs(float(t) - median) / mad > 3.5]
            methods.append({"method": "monthly_total_modified_z", "column": name, "applied": True, "months": len(months)})
            if odd:
                flag("statistical_anomaly", "monthly_total_modified_z", name, [], f"{len(odd)} month(s) have unusual totals: "
                     + ", ".join(f"{m} ({t:,.2f})" for m, t in sorted(odd)), months=[{"month": m, "total": t} for m, t in sorted(odd)],
                     caveats=["Seasonality can make a month legitimately different."])
        elif len(months) >= 2:
            methods.append({"method": "monthly_total_modified_z", "column": name, "applied": False,
                            "reason": f"Only {len(months)} months of data; at least 12 are needed to judge a month."})
    if len(a_idx) >= 1 and d_idx is not None:
        repeats = [rows for rows in keyed.values() if len(rows) > 1]
        if repeats:
            flag("data_quality_issue", "same_amount_same_date", amounts[0], [r for g in repeats for r in g],
                 f"{len(repeats)} group(s) of rows share both the amount and the date.",
                 examples=[{"rows": g[:8]} for g in repeats[:5]],
                 caveats=["Could be double entries or genuine repeats; the data alone cannot say."])
    if weekend and d_idx is not None:
        share = len(weekend) / max(1, profile["rows"])
        methods.append({"method": "weekend_dates", "column": dates, "applied": True})
        if share < 0.5:
            flag("rule_based_exception", "weekend_dates", dates, [r for r, _ in weekend],
                 f"{len(weekend)} row(s) are dated on a Saturday or Sunday.",
                 caveats=["Weekend activity may be normal for some businesses; public holidays are not checked."])
    if future:
        flag("data_quality_issue", "future_dates", dates, [r for r, _ in future], f"{len(future)} row(s) are dated after today.")
    if len(id_numbers) >= 10:
        ordered = sorted(id_numbers)
        gaps = []
        for (a, _), (b, r) in zip(ordered, ordered[1:]):
            if b - a > 1:
                gaps.append((a, b, r))
        counts = Counter(n for n, _ in id_numbers)
        methods.append({"method": "sequence_gaps", "column": ids, "applied": True})
        if gaps and sum(b - a - 1 for a, b, _ in gaps) <= len(id_numbers):
            flag("rule_based_exception", "sequence_gaps", ids, [r for _, _, r in gaps],
                 f"{len(gaps)} gap(s) in the numeric part of '{ids}' ({sum(b - a - 1 for a, b, _ in gaps)} missing numbers).",
                 examples=[{"after": a, "before": b} for a, b, _ in gaps[:5]],
                 caveats=["Missing numbers may be voided, filed elsewhere or outside this extract."])
        repeated = [n for n, c in counts.items() if c > 1]
        if repeated:
            flag("data_quality_issue", "repeated_identifier", ids, [r for n, r in id_numbers if n in set(repeated)],
                 f"{len(repeated)} identifier number(s) appear more than once.")
    return {"dataset_id": dataset["id"], "flags": flags, "methods": methods,
            "counts": dict(Counter(f["class"] for f in flags)),
            "columns": {"amount": amounts, "date": dates, "identifier": ids},
            "scope": {"rows_examined": profile["rows"], "complete": True},
            "policy": "These are statistical and rule-based prompts for review. They do not indicate intent or wrongdoing."}
