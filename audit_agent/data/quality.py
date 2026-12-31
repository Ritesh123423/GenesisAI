"""Data-quality detection, cleaning proposals and approved application.

Three separate steps, so nothing is changed by looking:

* ``detect``   reads a dataset and reports issues with row locations.
* ``propose``  turns issues into a cleaning plan: original -> proposed, why,
               how many cells, whether it can be undone and whether the choice
               is a judgement. Nothing is written.
* ``apply``    runs only the items the user approved (with their chosen policy)
               through the transformation engine, producing a NEW dataset.
               The original dataset is never modified.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any

from audit_agent.data import transform
from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, is_blank, normalise_key

EXAMPLES = 5
ROW_LIST = 25


def _issue(code: str, severity: str, title: str, count: int, *, column: str | None = None,
           rows: list[int] | None = None, detail: str = "", examples: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {"code": code, "severity": severity, "title": title, "column": column, "count": count,
            "rows": (rows or [])[:ROW_LIST], "rows_truncated": len(rows or []) > ROW_LIST, "detail": detail,
            "examples": (examples or [])[:EXAMPLES]}


def detect(store: DatasetStore, dataset: dict[str, Any], profile: dict[str, Any]) -> dict[str, Any]:
    """Issues found in the loaded rows. Reads only."""
    names = [c["name"] for c in dataset["columns"]]
    by_name = {c["name"]: c for c in profile["columns"]}
    issues: list[dict[str, Any]] = []
    spaced: dict[int, list[tuple[int, str]]] = defaultdict(list)
    wrong_type: dict[int, list[tuple[int, str]]] = defaultdict(list)
    ambiguous: dict[int, list[tuple[int, str]]] = defaultdict(list)
    blank_rows: list[int] = []
    negative: dict[int, list[int]] = defaultdict(list)
    missing_rows: dict[int, list[int]] = defaultdict(list)
    seen_rows: dict[tuple[Any, ...], list[int]] = {}
    for number, values in store.iter_rows(dataset["id"]):
        if all(classify(v)[0] == "empty" for v in values):
            blank_rows.append(number)
            continue
        seen_rows.setdefault(tuple(normalise_key(v) for v in values), []).append(number)
        for index, value in enumerate(values):
            kind, parsed = classify(value)
            inferred = by_name[names[index]]["inferred_type"]
            if kind == "empty":
                if is_blank(value) and len(missing_rows[index]) < ROW_LIST:
                    missing_rows[index].append(number)
                continue
            if isinstance(value, str) and (value != value.strip() or "  " in value):
                if len(spaced[index]) < 200:
                    spaced[index].append((number, value))
            if inferred in {"integer", "decimal"} and kind not in NUMERIC_KINDS and len(wrong_type[index]) < 200:
                wrong_type[index].append((number, str(value)))
            if inferred == "date" and kind == "text" and len(wrong_type[index]) < 200:
                wrong_type[index].append((number, str(value)))
            if kind == "date_ambiguous" and len(ambiguous[index]) < 200:
                ambiguous[index].append((number, str(value)))
            if kind in NUMERIC_KINDS and parsed < 0 and "amount" in {r["role"] for r in by_name[names[index]]["roles"]}:
                if len(negative[index]) < 200:
                    negative[index].append(number)

    for entry in profile["columns"]:
        i, name = entry["index"], entry["name"]
        if entry["inferred_type"] == "empty":
            issues.append(_issue("empty_column", "info", "Column has no values", len(names), column=name))
            continue
        if entry["missing"]:
            issues.append(_issue("missing_values", "warning" if entry["missing_pct"] >= 5 else "info", "Missing values",
                                 entry["missing"], column=name, rows=missing_rows[i],
                                 detail=f"{entry['missing_pct']}% of rows are blank."))
        if spaced[i]:
            issues.append(_issue("whitespace", "info", "Leading, trailing or repeated spaces", len(spaced[i]), column=name,
                                 rows=[r for r, _ in spaced[i]], examples=[{"row": r, "value": v} for r, v in spaced[i]]))
        if wrong_type[i]:
            issues.append(_issue("invalid_values", "warning", f"Values that do not fit the column's {entry['inferred_type']} type",
                                 entry.get("invalid_count", len(wrong_type[i])), column=name, rows=[r for r, _ in wrong_type[i]],
                                 examples=[{"row": r, "value": v} for r, v in wrong_type[i]]))
        if ambiguous[i]:
            issues.append(_issue("ambiguous_dates", "warning", "Dates whose day/month order cannot be known",
                                 len(ambiguous[i]), column=name, rows=[r for r, _ in ambiguous[i]],
                                 detail="Both parts are 12 or less, so 03/04/2026 could be 3 April or 4 March.",
                                 examples=[{"row": r, "value": v} for r, v in ambiguous[i]]))
        variants = (entry.get("text") or {}).get("case_or_spelling_variants") or []
        if variants:
            issues.append(_issue("spelling_variants", "warning", "Values that look like the same thing written differently",
                                 sum(len(g) for g in variants), column=name,
                                 examples=[{"values": group} for group in variants]))
        numeric = entry.get("numeric") or {}
        if numeric.get("outlier_candidates"):
            issues.append(_issue("outlier_candidates", "info", "Unusually large or small values", numeric["outlier_candidates"],
                                 column=name, rows=[o["row"] for o in numeric.get("outlier_examples", [])],
                                 examples=numeric.get("outlier_examples", []),
                                 detail="Statistical candidates only; an unusual value can be perfectly correct."))
        if negative[i]:
            issues.append(_issue("negative_amounts", "info", "Negative amounts", len(negative[i]), column=name,
                                 rows=negative[i], detail="May be credits, reversals or sign errors; the data cannot say which."))
        if "mixed_types" in entry["flags"]:
            issues.append(_issue("mixed_types", "warning", "Column mixes several kinds of value", entry["count"], column=name,
                                 detail=str(entry["kinds"])))
    groups = [rows for rows in seen_rows.values() if len(rows) > 1]
    if groups:
        issues.append(_issue("duplicate_rows", "warning", "Rows that repeat exactly (ignoring case and spacing)",
                             sum(len(g) - 1 for g in groups), rows=[r for g in groups for r in g],
                             examples=[{"rows": g[:10]} for g in groups]))
    if blank_rows:
        issues.append(_issue("blank_rows", "info", "Rows with no values at all", len(blank_rows), rows=blank_rows))
    for warning in profile.get("warnings") or []:
        if warning.get("code") in {"duplicate_headers", "missing_headers", "repeated_header_rows", "cached_values"}:
            issues.append(_issue("load_" + warning["code"], "info", "Noted while loading the file", 1,
                                 detail=str(warning.get("message") or warning)))
    order = {"warning": 0, "info": 1}
    issues.sort(key=lambda x: (order.get(x["severity"], 2), x["code"]))
    return {"dataset_id": dataset["id"], "issues": issues, "counts": dict(Counter(i["code"] for i in issues)),
            "quality": profile["dataset"]["quality"],
            "note": "Detection only. Nothing in the dataset was changed."}


# ------------------------------------------------------------------ proposals

def _canonical(group: list[str], counts: dict[str, int]) -> str:
    return max(group, key=lambda v: (counts.get(v, 0), v == v.strip(), v))


def propose(store: DatasetStore, dataset: dict[str, Any], profile: dict[str, Any], issues: dict[str, Any]) -> dict[str, Any]:
    """A cleaning plan. Items that need a decision carry ``options``; none is applied by proposing."""
    items: list[dict[str, Any]] = []
    by_name = {c["name"]: c for c in profile["columns"]}

    def add(code: str, column: str | None, title: str, step: dict[str, Any] | None, affected: int, reason: str, *,
            examples: list[dict[str, Any]], confidence: str, ambiguity: str | None = None, requires_approval: bool,
            reversible: bool = True, options: list[dict[str, Any]] | None = None) -> None:
        items.append({"id": f"c{len(items) + 1}", "issue": code, "column": column, "title": title, "step": step,
                      "affected_count": affected, "reason": reason, "examples": examples[:EXAMPLES],
                      "confidence": confidence, "ambiguity": ambiguity, "requires_approval": requires_approval,
                      "reversible": reversible,
                      "reversibility": "The original dataset is kept unchanged; this creates a new dataset, so it can be discarded.",
                      "options": options or [], "needs_decision": bool(options)})

    for issue in issues["issues"]:
        code, column = issue["code"], issue["column"]
        if code == "whitespace":
            sample = [{"row": e["row"], "original": e["value"], "proposed": " ".join(e["value"].split())} for e in issue["examples"]]
            add(code, column, f"Trim spaces in '{column}'",
                {"op": "trim_whitespace", "params": {"columns": [column], "collapse_spaces": True}}, issue["count"],
                "Extra spaces make identical values look different when grouping or matching.", examples=sample,
                confidence="high", requires_approval=True)
        elif code == "spelling_variants":
            counts = {v["value"]: v["count"] for v in by_name[column]["text"]["top_values"]}
            for group in issue["examples"]:
                values = group["values"]
                counts = counts or {}
                canonical = _canonical(values, counts)
                mapping = {v: canonical for v in values if v != canonical}
                if not mapping:
                    continue
                add(code, column, f"Merge variants of '{canonical.strip()}' in '{column}'",
                    {"op": "merge_categories", "params": {"column": column, "mapping": mapping}}, len(mapping),
                    "These values differ only in case, spacing or small spelling changes.",
                    examples=[{"original": k, "proposed": v} for k, v in mapping.items()],
                    confidence="medium", ambiguity="Similar spelling does not prove they are the same party; confirm each group.",
                    requires_approval=True)
        elif code == "ambiguous_dates":
            add(code, column, f"Dates in '{column}' with unknown day/month order", None, issue["count"],
                "The file does not say whether 03/04/2026 is 3 April or 4 March; guessing could silently change periods.",
                examples=[{"row": e["row"], "original": e["value"]} for e in issue["examples"]], confidence="low",
                ambiguity="Day/month order is unknown.", requires_approval=True,
                options=[{"choice": "leave", "label": "Leave these dates as they are (recommended)"},
                         {"choice": "dmy", "label": "Read them as day/month/year", "step": {"op": "standardise_dates", "params": {"columns": [column], "on_ambiguous": "dmy"}}},
                         {"choice": "mdy", "label": "Read them as month/day/year", "step": {"op": "standardise_dates", "params": {"columns": [column], "on_ambiguous": "mdy"}}}])
        elif code == "duplicate_rows":
            add(code, None, "Exact duplicate rows", None, issue["count"],
                "Identical rows may be double entries, or genuine repeats such as two identical purchases.",
                examples=[{"rows": e["rows"]} for e in issue["examples"]], confidence="medium",
                ambiguity="Only someone who knows the business can say whether a repeat is an error.", requires_approval=True,
                options=[{"choice": "keep", "label": "Keep all rows (recommended until reviewed)"},
                         {"choice": "keep_first", "label": "Remove later copies, keep the first of each", "step": {"op": "deduplicate", "params": {"keep": "first"}}}])
        elif code == "missing_values":
            add(code, column, f"Missing values in '{column}'", None, issue["count"],
                "Filling or dropping changes totals and averages, so a value or rule must be chosen.",
                examples=[{"row": r} for r in issue["rows"]], confidence="low", requires_approval=True,
                ambiguity="The right treatment depends on what a blank means in this column.",
                options=[{"choice": "leave", "label": "Leave blank (recommended)"},
                         {"choice": "fill", "label": "Fill with a value you provide", "needs_value": True},
                         {"choice": "drop_rows", "label": "Drop rows where it is blank", "step": {"op": "filter", "params": {"conditions": [{"column": column, "operator": "not_null"}]}}}])
        elif code in {"outlier_candidates", "negative_amounts", "invalid_values", "mixed_types"}:
            add(code, column, f"{issue['title']} in '{column}'", None, issue["count"],
                "Reported for review. No automatic change is proposed because the right action depends on the source.",
                examples=issue["examples"] or [{"row": r} for r in issue["rows"]], confidence="low", requires_approval=True,
                ambiguity=issue["detail"] or None,
                options=[{"choice": "leave", "label": "Leave as they are (recommended)"}])
        elif code == "blank_rows":
            add(code, None, "Rows with no values", {"op": "drop_blank_rows", "params": {}}, issue["count"],
                "Rows with nothing in any column carry no information.", examples=[{"row": r} for r in issue["rows"]],
                confidence="high", requires_approval=True)
    return {"dataset_id": dataset["id"], "items": items,
            "policy": "Nothing is applied until you approve items. Duplicates, missing values, ambiguous dates and outliers are "
                      "never changed without an explicit choice.",
            "counts": {"proposed": len(items), "need_decision": sum(i["needs_decision"] for i in items)}}


def build_steps(plan: dict[str, Any], approvals: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Turn approvals into transformation steps. Returns ``(steps, applied_items)``; rejects invalid choices."""
    by_id = {item["id"]: item for item in plan["items"]}
    steps: list[dict[str, Any]] = []
    applied: list[dict[str, Any]] = []
    fills: dict[str, Any] = {}
    for approval in approvals:
        item = by_id.get(approval.get("id"))
        if not item:
            raise transform.TransformError(f"Unknown cleaning item '{approval.get('id')}'.")
        step = item["step"]
        choice = approval.get("choice")
        if item["options"]:
            if not choice:
                raise transform.TransformError(f"'{item['title']}' needs a choice: {[o['choice'] for o in item['options']]}.")
            option = next((o for o in item["options"] if o["choice"] == choice), None)
            if option is None:
                raise transform.TransformError(f"'{choice}' is not an option for '{item['title']}'.")
            if choice == "fill":
                if "value" not in approval:
                    raise transform.TransformError(f"Filling '{item['column']}' needs the value to insert.")
                fills[item["column"]] = approval["value"]
                applied.append({**approval, "title": item["title"]})
                continue
            step = option.get("step")
        if step:
            steps.append(step)
        applied.append({**approval, "title": item["title"], "applied": bool(step)})
    if fills:
        steps.append({"op": "fill_missing", "params": {"values": fills}})
    return steps, applied


def apply(store: DatasetStore, plan: dict[str, Any], dataset: dict[str, Any], approvals: list[dict[str, Any]], *,
          engagement_id: str, org_id: str, user_id: str | None, name: str | None = None) -> dict[str, Any]:
    steps, applied = build_steps(plan, approvals)
    if not steps:
        return {"dataset": None, "applied": applied, "note": "The approved choices change nothing, so no new dataset was made."}
    result = transform.run(store, engagement_id=engagement_id, org_id=org_id, user_id=user_id, inputs=[dataset],
                           steps=steps, name=name or f"{dataset['name']} (cleaned)", kind="cleaning")
    result["applied"] = applied
    return result
