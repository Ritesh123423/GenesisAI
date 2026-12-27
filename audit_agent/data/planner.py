"""Natural-language data questions: typed plan -> validation -> deterministic execution -> checks -> explanation.

The wording is read by rules first. A column is never chosen silently when the
request could mean more than one: the planner returns a clarification instead.
A language model may only propose a plan in the same typed schema (``validate_plan``
is the gate); it never runs code, SQL or shell, and never sees the full dataset.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Iterator

from audit_agent.data import anomaly, quality, transform
from audit_agent.data.profile import profile_dataset
from audit_agent.data.relationships import name_similarity
from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, to_date, to_decimal

INTENTS = ("total", "average", "count", "top_n", "group", "trend", "yoy", "filter", "unusual_months", "anomalies",
           "duplicates", "missing", "budget_variance", "combine", "unmatched", "clean", "summary", "profile")
MAX_RESULT_ROWS = 200
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
GROUP_WORDS = {  # the word used in a request -> column-name words that could mean it
    "customer": ["customer", "client", "party", "debtor", "buyer"], "vendor": ["vendor", "supplier", "payee", "creditor", "party"],
    "department": ["department", "dept", "cost centre", "cost center", "division"], "region": ["region", "area", "zone", "branch"],
    "category": ["category", "type", "class", "head"], "account": ["account", "ledger", "gl"],
    "product": ["product", "item", "sku"], "employee": ["employee", "staff", "emp"], "branch": ["branch", "location", "site"],
}
SCALE = {"lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "crore": 10_000_000, "crores": 10_000_000,
         "k": 1_000, "thousand": 1_000, "million": 1_000_000, "m": 1_000_000, "mn": 1_000_000, "billion": 1_000_000_000}


class Clarify(Exception):
    def __init__(self, question: str, options: list[str] | None = None, field: str | None = None) -> None:
        super().__init__(question)
        self.question, self.options, self.field = question, options or [], field


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _stem(word: str) -> str:
    return word[:-3] + "y" if word.endswith("ies") else word[:-1] if word.endswith("s") and len(word) > 3 else word


def parse_number(text: str) -> Decimal | None:
    match = re.search(r"(?:₹|rs\.?|inr|\$|usd|npr)?\s*(\d[\d,]*(?:\.\d+)?)\s*(lakhs?|lac|crores?|k|thousand|million|mn|m|billion)?\b",
                      text.casefold())
    if not match:
        return None
    value = Decimal(match.group(1).replace(",", ""))
    return value * SCALE[match.group(2)] if match.group(2) else value


# ------------------------------------------------------------ column choice

def _roles(col: dict[str, Any]) -> set[str]:
    return {r["role"] for r in col["roles"]}


def _score(col: dict[str, Any], words: list[str]) -> float:
    name_words = {_stem(w) for w in _words(col["name"])}
    asked = {_stem(w) for w in words}
    overlap = len(name_words & asked) / max(1, len(name_words))
    return max(overlap, name_similarity(" ".join(words), col["name"]) * 0.6)


def _hinted(profile: dict[str, Any], hint: str | None, types: set[str] | None = None) -> dict[str, Any] | None:
    """The column the user named when answering a clarification question."""
    if not hint:
        return None
    return next((c for c in profile["columns"] if c["name"].casefold() == str(hint).strip().casefold()
                 and (types is None or c["inferred_type"] in types)), None)


def pick_measure(profile: dict[str, Any], prompt: str, hint: str | None = None) -> dict[str, Any]:
    chosen = _hinted(profile, hint, {"integer", "decimal"})
    if chosen:
        return chosen
    numeric = [c for c in profile["columns"] if c["inferred_type"] in {"integer", "decimal"}]
    if not numeric:
        raise Clarify("This data has no numeric column to calculate on. Which column holds the amounts?",
                      [c["name"] for c in profile["columns"]][:12], "measure")
    words = _words(prompt)
    named = [(c, _score(c, words)) for c in numeric]
    best = max(s for _, s in named)
    top = [c for c, s in named if s == best and s >= 0.5]
    if len(top) == 1:
        return top[0]
    money = [c for c in numeric if "amount" in _roles(c)]
    pool = top or money or numeric
    exact = [c for c in pool if c["name"].casefold() in {"amount", "amt", "value", "total"}]
    if len(exact) == 1:
        return exact[0]
    if len(pool) == 1:
        return pool[0]
    raise Clarify("More than one column could be the amount. Which should I use?", [c["name"] for c in pool][:8], "measure")


def pick_group(profile: dict[str, Any], phrase: str, hint: str | None = None) -> dict[str, Any]:
    chosen = _hinted(profile, hint)
    if chosen:
        return chosen
    words = [_stem(w) for w in _words(phrase)]
    wanted: list[str] = []
    for word in words:
        wanted += GROUP_WORDS.get(word, [word])
    candidates = [c for c in profile["columns"] if c["inferred_type"] in {"text", "mixed", "integer"} and c["distinct"] > 1]
    scored = sorted(((max(_score(c, [w]) for w in wanted) if wanted else 0.0, c) for c in candidates), key=lambda p: -p[0])
    good = [c for s, c in scored if s >= 0.5]
    if not good:
        raise Clarify(f"I could not tell which column means '{phrase.strip()}'. Which should I group by?",
                      [c["name"] for _, c in scored[:8]], "group_by")
    if len(good) > 1 and _score(good[0], wanted) == _score(good[1], wanted):
        raise Clarify(f"'{phrase.strip()}' could be more than one column. Which should I group by?",
                      [c["name"] for c in good[:6]], "group_by")
    return good[0]


def pick_date(profile: dict[str, Any], hint: str | None = None) -> dict[str, Any]:
    chosen = _hinted(profile, hint, {"date"})
    if chosen:
        return chosen
    dates = [c for c in profile["columns"] if c["inferred_type"] == "date"]
    if len(dates) == 1:
        return dates[0]
    if not dates:
        raise Clarify("This data has no date column I can read. Which column holds the dates?",
                      [c["name"] for c in profile["columns"]][:10], "date_column")
    raise Clarify("There is more than one date column. Which should I use?", [c["name"] for c in dates][:6], "date_column")


# --------------------------------------------------------------------- intent

def detect_intent(prompt: str) -> str | None:
    t = " ".join(prompt.casefold().split())
    rules = (
        ("combine", r"\b(?:combine|merge|stack|append|consolidate)\b.*\b(?:files?|sheets?|datasets?|statements?)\b"),
        ("unmatched", r"\bunmatched\b|\bnot\s+(?:found|matched)\b|\bmissing\s+(?:from|in)\b|"
                      r"\bcompare\b.*\b(?:files?|sheets?|datasets?|statements?|workbooks?|ledgers?|tables?)\b"),
        ("budget_variance", r"\bactual\b.*\bbudget\b|\bbudget\b.*\bactual\b|\bbudget\w*\b.*\bvariance\b|\bvariance\b.*\bbudget"),
        ("clean", r"\bclean(?:ing)?\b|\btidy\b|\bfix\s+(?:the\s+)?data\b|\bstandardi[sz]e\b"),
        ("duplicates", r"\bduplicat\w*|\brepeated\s+(?:entries|payments|rows)\b"),
        ("unusual_months", r"\b(?:unusual|abnormal|odd|spike|outlier)\w*\s+months?\b|\bmonths?\b.*\b(?:unusual|abnormal|spike)\b"),
        ("anomalies", r"\banomal\w*|\boutliers?\b|\bunusual\b|\bsuspicious\b|\bbenford\b|\bexceptions?\b"),
        ("missing", r"\bmissing\s+(?:values?|data|fields?|entries)\b|\bblank(?:s)?\b|\bnull\w*|\bincomplete\b"),
        ("yoy", r"\byear[- ]over[- ]year\b|\byoy\b|\bvs\.?\s+(?:last|previous)\s+year\b|\bcompared?\s+to\s+(?:last|previous)\s+year\b"),
        ("trend", r"\btrend\b|\bmonthly\b|\bby\s+month\b|\bper\s+month\b|\bquarterly\b|\bby\s+quarter\b|\bover\s+time\b|\bby\s+year\b|\byearly\b|\bannual\b"),
        ("top_n", r"\btop\s+\d*|\bhighest\b|\blargest\b|\bbiggest\b|\bbottom\s+\d+|\blowest\b|\bsmallest\b"),
        ("summary", r"\bmanagement\s+summary\b|\bexecutive\s+summary\b|\bsummar(?:y|ise|ize)\b.*\b(?:data|dataset|file|workbook|spreadsheet)\b|\boverview\b"),
        ("profile", r"\bprofil\w*|\bdata\s+quality\b|\bcolumn\s+(?:types?|statistics|summary)\b"),
        ("average", r"\baverage\b|\bmean\b|\bavg\b|\btypical\b"),
        ("filter", r"\b(?:above|over|greater\s+than|more\s+than|exceed\w*|below|under|less\s+than|at\s+least|at\s+most|between)\b.*\d|[<>]=?\s*\d"),
        ("group", r"\b(?:group(?:ed)?\s+by|by|per|for\s+each|breakdown\s+by|split\s+by)\s+[a-z]"),
        ("count", r"\bhow\s+many\b|\bnumber\s+of\b|\bcount\b"),
        ("total", r"\btotal\b|\bsum\b|\bhow\s+much\b|\baggregate\b"),
    )
    for intent, pattern in rules:
        if re.search(pattern, t):
            return intent
    return None


def _filters(prompt: str, profile: dict[str, Any], measure: dict[str, Any] | None) -> list[dict[str, Any]]:
    t = prompt.casefold()
    out: list[dict[str, Any]] = []
    if measure is not None:
        between = re.search(r"between\s+(.{1,25}?)\s+and\s+(.{1,25}?)(?:\s|$|[.,?])", t)
        if between and parse_number(between.group(1)) is not None and parse_number(between.group(2)) is not None:
            out.append({"column": measure["name"], "operator": "between",
                        "values": [str(parse_number(between.group(1))), str(parse_number(between.group(2)))]})
        else:
            for operator, pattern in (("gt", r"(?:above|over|greater\s+than|more\s+than|exceed\w*|>)\s*(?:rs\.?|₹|inr|\$)?\s*(\d.{0,22})"),
                                      ("ge", r"(?:at\s+least|>=)\s*(?:rs\.?|₹|inr|\$)?\s*(\d.{0,22})"),
                                      ("lt", r"(?:below|under|less\s+than|<)\s*(?:rs\.?|₹|inr|\$)?\s*(\d.{0,22})"),
                                      ("le", r"(?:at\s+most|<=)\s*(?:rs\.?|₹|inr|\$)?\s*(\d.{0,22})")):
                m = re.search(pattern, t)
                if m and parse_number(m.group(1)) is not None:
                    out.append({"column": measure["name"], "operator": operator, "value": str(parse_number(m.group(1)))})
                    break
    for col in profile["columns"]:
        if col["inferred_type"] != "text" or "category" not in _roles(col):
            continue
        for item in (col.get("text") or {}).get("top_values", []):
            value = str(item["value"]).strip()
            if len(value) >= 3 and re.search(rf"(?<![a-z0-9]){re.escape(value.casefold())}(?![a-z0-9])", t):
                out.append({"column": col["name"], "operator": "eq", "value": value})
    year = re.search(r"\b(?:in|during|for|of)\s+(?:(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+)?((?:19|20)\d\d)\b", t)
    if year:
        date_cols = [c for c in profile["columns"] if c["inferred_type"] == "date"]
        if len(date_cols) == 1:
            y = int(year.group(2))
            if year.group(1):
                m = MONTHS[year.group(1)]
                end = (y + (m == 12), m % 12 + 1)
                out += [{"column": date_cols[0]["name"], "operator": "ge", "value": f"{y}-{m:02d}-01"},
                        {"column": date_cols[0]["name"], "operator": "lt", "value": f"{end[0]}-{end[1]:02d}-01"}]
            else:
                out += [{"column": date_cols[0]["name"], "operator": "ge", "value": f"{y}-01-01"},
                        {"column": date_cols[0]["name"], "operator": "lt", "value": f"{y + 1}-01-01"}]
    return out


def build_plan(prompt: str, dataset: dict[str, Any], profile: dict[str, Any], intent: str | None = None,
               hints: dict[str, Any] | None = None) -> dict[str, Any]:
    """A typed plan, or Clarify. Never guesses between columns."""
    hints = hints or {}
    intent = intent or detect_intent(prompt)
    if intent is None:
        raise Clarify("I could not tell what to calculate. For example: total amount, top 10 customers by amount, "
                      "monthly trend, duplicates, or missing values. What would you like?")
    t = prompt.casefold()
    plan: dict[str, Any] = {"intent": intent, "dataset_id": dataset["id"], "filters": [], "assumptions": []}
    needs_measure = intent in {"total", "average", "top_n", "group", "trend", "yoy", "filter", "unusual_months", "summary"} \
        or (intent == "count" and re.search(r"\b(?:above|over|below|under|exceed)", t))
    measure = pick_measure(profile, prompt, hints.get("measure")) if needs_measure and intent != "summary" else None
    if intent == "summary":
        measure = next((c for c in profile["columns"] if "amount" in _roles(c)), None)
    if measure:
        plan["measure"] = measure["name"]
    plan["filters"] = _filters(prompt, profile, measure)
    if intent in {"trend", "yoy", "unusual_months"}:
        plan["date_column"] = pick_date(profile, hints.get("date_column"))["name"]
        plan["period"] = ("year" if intent == "yoy" or re.search(r"\byear(?:ly)?\b|\bannual", t) and not re.search(r"month", t)
                          else "quarter" if "quarter" in t else "month")
        if intent == "trend":
            by = re.search(r"\b(?:by|per|for\s+each)\s+(?!month|quarter|year)([a-z ]{3,30}?)(?:\s+(?:and|in|for|over|during)\b|$|[.,?])", t)
            if by and by.group(1).strip() not in {"the", "a"}:
                try:
                    plan["group_by"] = [pick_group(profile, by.group(1))["name"]]
                except Clarify:
                    pass
    if intent in {"top_n", "group"}:
        match = re.search(r"\b(?:by|per|for\s+each|group(?:ed)?\s+by)\s+([a-z][a-z ]{1,30}?)(?:\s+(?:and|in|for|with|where|during|above|over|below|under)\b|$|[.,?])", t)
        phrase = match.group(1) if match else None
        top = re.search(r"\b(?:top|bottom|highest|largest|biggest|lowest|smallest)\s+(\d+)?\s*([a-z][a-z ]{1,25}?)(?:\s+(?:by|in|for|with|and|during)\b|$|[.,?])", t)
        if top:
            plan["n"] = int(top.group(1)) if top.group(1) else 10
            if not top.group(1):
                plan["assumptions"].append("No number was given, so the top 10 are shown.")
            plan["direction"] = "asc" if re.search(r"bottom|lowest|smallest", t) else "desc"
            phrase = phrase if phrase and intent == "group" else top.group(2)
        if hints.get("group_by"):
            phrase = hints["group_by"]
        if not phrase:
            raise Clarify("What should I group by (for example customer, vendor or department)?",
                          [c["name"] for c in profile["columns"] if "category" in _roles(c) or c["inferred_type"] == "text"][:8],
                          "group_by")
        chosen = pick_group(profile, phrase, hints.get("group_by"))
        plan["group_by"] = [chosen["name"]]
        if "spelling_variants" in chosen.get("flags", []) or "whitespace" in chosen.get("flags", []):
            plan["assumptions"].append(f"'{chosen['name']}' has values that differ only by case or spacing; they are counted separately. "
                                       "Ask me to clean the data to merge them.")
        plan["function"] = "count_all" if re.search(r"\bnumber\s+of|\bcount|\bhow\s+many", t) else "sum"
    if intent == "budget_variance":
        names = {c["name"]: c for c in profile["columns"] if c["inferred_type"] in {"integer", "decimal"}}
        actual = [n for n in names if re.search(r"actual|spent|expend", n.casefold())]
        budget = [n for n in names if re.search(r"budget|plan|forecast|target", n.casefold())]
        if len(actual) != 1 or len(budget) != 1:
            raise Clarify("Which column is the actual and which is the budget?", list(names)[:10], "measure")
        plan.update({"actual": actual[0], "budget": budget[0]})
        match = re.search(r"\b(?:by|per|for\s+each)\s+([a-z][a-z ]{1,25}?)(?:\s+(?:and|in|for)\b|$|[.,?])", t)
        if match:
            plan["group_by"] = [pick_group(profile, match.group(1))["name"]]
    return plan


def validate_plan(plan: Any, dataset: dict[str, Any]) -> list[str]:
    """Problems with a plan, whoever wrote it. An empty list means it may run."""
    problems: list[str] = []
    if not isinstance(plan, dict) or plan.get("intent") not in INTENTS:
        return [f"intent must be one of {list(INTENTS)}"]
    names = {c["name"] for c in dataset["columns"]}
    for key in ("measure", "date_column", "actual", "budget"):
        if plan.get(key) and plan[key] not in names:
            problems.append(f"{key} '{plan[key]}' is not a column")
    for column in plan.get("group_by") or []:
        if column not in names:
            problems.append(f"group_by '{column}' is not a column")
    for f in plan.get("filters") or []:
        if f.get("column") not in names or f.get("operator") not in transform.OPERATORS:
            problems.append(f"filter {f!r} is not valid")
    if plan.get("n") is not None and not (isinstance(plan["n"], int) and 1 <= plan["n"] <= 10_000):
        problems.append("n must be a whole number from 1 to 10000")
    return problems


# ------------------------------------------------------------------ execution

def _passing(store: DatasetStore, dataset: dict[str, Any], filters: list[dict[str, Any]]) -> Iterator[tuple[int, list[Any]]]:
    names = [c["name"] for c in dataset["columns"]]
    checks = [(names.index(f["column"]), f["operator"], f.get("value"), f.get("values")) for f in filters]
    for number, values in store.iter_rows(dataset["id"]):
        if all(transform.evaluate_condition(values[i], o, v, vs) for i, o, v, vs in checks):
            yield number, values


def _scalar(store: DatasetStore, dataset: dict[str, Any], plan: dict[str, Any]) -> dict[str, Any]:
    names = [c["name"] for c in dataset["columns"]]
    idx = names.index(plan["measure"]) if plan.get("measure") else None
    total, used, rows, excluded, blank = Decimal(0), 0, 0, 0, 0
    low = high = None
    refs: list[int] = []
    for number, values in _passing(store, dataset, plan["filters"]):
        rows += 1
        if idx is None:
            continue
        kind, parsed = classify(values[idx])
        if kind in NUMERIC_KINDS:
            total += parsed
            used += 1
            low = parsed if low is None or parsed < low else low
            high = parsed if high is None or parsed > high else high
            if len(refs) < 5:
                refs.append(number)
        elif kind == "empty":
            blank += 1
        else:
            excluded += 1
    return {"rows_matching": rows, "numeric_values": used, "total": total, "non_numeric_excluded": excluded,
            "blank_in_measure": blank, "min": low, "max": high, "example_rows": refs}


def _fmt(value: Any) -> str:
    if isinstance(value, Decimal):
        text = f"{value:,.2f}"
        return text[:-3] if text.endswith(".00") else text
    return str(value)


def run(store: DatasetStore, dataset: dict[str, Any], plan: dict[str, Any], profile: dict[str, Any], *, engagement_id: str,
        org_id: str, user_id: str | None) -> dict[str, Any]:
    """Execute a validated plan. Returns result, checks, explanation, assumptions and limitations."""
    problems = validate_plan(plan, dataset)
    if problems:
        raise transform.TransformError("The plan is not valid: " + "; ".join(problems))
    intent = plan["intent"]
    filters = plan["filters"]
    sources = [{"dataset_id": dataset["id"], "evidence_id": dataset.get("evidence_id"), "name": dataset["name"],
                "sheet": dataset.get("sheet"), "columns": [c for c in [plan.get("measure"), plan.get("date_column"),
                *(plan.get("group_by") or []), *[f["column"] for f in filters]] if c]}]
    result: dict[str, Any] = {}
    checks: list[dict[str, Any]] = []
    limits: list[str] = []
    derived_id: str | None = None
    scope = (dataset.get("meta") or {}).get("scope") or {}
    if scope.get("complete") is False:
        limits.append(f"Only the first {scope.get('rows_loaded'):,} rows of the file were loaded, so results cover those rows only.")

    def table(steps: list[dict[str, Any]], title: str) -> dict[str, Any]:
        nonlocal derived_id
        made = transform.run(store, engagement_id=engagement_id, org_id=org_id, user_id=user_id, inputs=[dataset],
                             steps=steps, name=title, kind="analysis")
        derived_id = made["dataset"]["id"]
        page = store.page(derived_id, 0, MAX_RESULT_ROWS)
        return {"kind": "table", "dataset_id": derived_id, "columns": [c["name"] for c in made["dataset"]["columns"]],
                "rows": [p["values"] for p in page], "row_count": made["dataset"]["row_count"],
                "shown": len(page), "operation_id": made["operation_id"]}

    flt = [{"op": "filter", "params": {"conditions": filters}}] if filters else []
    if intent in {"total", "average", "count", "filter"}:
        s = _scalar(store, dataset, plan)
        measure = plan.get("measure")
        if intent == "total":
            result = {"kind": "scalar", "label": f"Total of {measure}", "value": str(s["total"]), "rows_used": s["numeric_values"]}
            text = f"The total of **{measure}** is **{_fmt(s['total'])}** across {s['numeric_values']:,} rows."
        elif intent == "average":
            if not s["numeric_values"]:
                raise Clarify(f"No numeric values were found in '{measure}' for those rows.")
            mean = s["total"] / s["numeric_values"]
            result = {"kind": "scalar", "label": f"Average of {measure}", "value": str(mean), "rows_used": s["numeric_values"],
                      "min": str(s["min"]), "max": str(s["max"])}
            text = (f"The average **{measure}** is **{_fmt(mean)}** over {s['numeric_values']:,} rows "
                    f"(smallest {_fmt(s['min'])}, largest {_fmt(s['max'])}).")
        elif intent == "count":
            result = {"kind": "scalar", "label": "Rows counted", "value": str(s["rows_matching"])}
            text = f"There are **{s['rows_matching']:,}** matching rows."
        else:
            result = table(flt + [{"op": "sort", "params": {"by": [{"column": measure, "direction": "desc"}]}}],
                           f"Rows where {measure} meets the condition")
            text = (f"**{s['rows_matching']:,}** rows match, totalling **{_fmt(s['total'])}** in {measure}. "
                    f"The matching rows are in the result table (largest first).")
        if s["non_numeric_excluded"]:
            limits.append(f"{s['non_numeric_excluded']:,} rows had text in '{measure}' and were left out of the calculation.")
        if s["blank_in_measure"]:
            limits.append(f"{s['blank_in_measure']:,} rows had no value in '{measure}'.")
        if intent == "total":
            full = _scalar(store, dataset, {**plan, "filters": []})
            checks.append({"check": "Rows used do not exceed rows in the dataset", "passed": s["numeric_values"] <= dataset["row_count"]})
            if not filters:
                checks.append({"check": "Total equals the profile's exact column sum",
                               "passed": str(full["total"]) == str(next((c["numeric"]["sum"] for c in profile["columns"] if c["name"] == measure), full["total"]))})
        sources[0]["example_rows"] = s["example_rows"]
    elif intent in {"top_n", "group"}:
        group, measure = plan["group_by"], plan.get("measure")
        agg = [{"column": measure, "function": "sum", "alias": f"Total {measure}"}, {"function": "count_all", "alias": "Rows"}]
        steps = flt + [{"op": "group_aggregate", "params": {"group_by": group, "aggregations": agg}},
                       {"op": "sort", "params": {"by": [{"column": f"Total {measure}", "direction": plan.get("direction", "desc")}]}}]
        if plan.get("n"):
            steps.append({"op": "limit", "params": {"n": plan["n"]}})
        result = table(steps, f"{measure} by {group[0]}")
        full = _scalar(store, dataset, plan)
        if not plan.get("n"):
            shown = sum((to_decimal(v[0]) or Decimal(0)) for _, v in store.iter_rows(derived_id, [len(group)]))
            checks.append({"check": f"Group totals add up to the overall total ({_fmt(full['total'])})", "passed": shown == full["total"]})
        lead = result["rows"][0] if result["rows"] else None
        text = (f"Grouped **{measure}** by **{group[0]}**: {result['row_count']:,} groups"
                + (f"; the highest is **{lead[0]}** at **{_fmt(to_decimal(lead[1]) or lead[1])}**." if lead else "."))
        if plan.get("n"):
            text = f"Top {plan['n']} **{group[0]}** by **{measure}**" + (f"; first is **{lead[0]}** at **{_fmt(to_decimal(lead[1]) or lead[1])}**." if lead else ".")
    elif intent in {"trend", "yoy"}:
        date_col, period, measure = plan["date_column"], plan["period"], plan["measure"]
        pre = [{"op": "date_period", "params": {"column": date_col, "period": "year" if period == "year" else "year_month", "name": "Period"}}]
        if period == "quarter":
            pre = [{"op": "date_period", "params": {"column": date_col, "period": "year", "name": "Year"}},
                   {"op": "date_period", "params": {"column": date_col, "period": "quarter", "name": "Quarter"}}]
        group = (["Year", "Quarter"] if period == "quarter" else ["Period"]) + (plan.get("group_by") or [])
        steps = flt + pre + [{"op": "group_aggregate", "params": {"group_by": group, "aggregations":
                [{"column": measure, "function": "sum", "alias": f"Total {measure}"}, {"function": "count_all", "alias": "Rows"}]}},
                {"op": "sort", "params": {"by": [{"column": g, "direction": "asc"} for g in group]}}]
        result = table(steps, f"{measure} by {period}")
        rows = result["rows"]
        undated = _scalar(store, dataset, {**plan, "filters": filters})["rows_matching"] - sum(int(r[-1]) for r in rows if str(r[-1]).isdigit())
        if undated > 0:
            limits.append(f"{undated:,} rows have no readable date, so they are not in any period.")
        text = f"**{measure}** by {period}: {result['row_count']} periods"
        if intent == "yoy":
            totals = {str(r[0]): to_decimal(r[1]) for r in rows} if not plan.get("group_by") else {}
            years = sorted(totals)
            change = [{"year": y, "total": str(totals[y]), "change_pct": (str(((totals[y] - totals[p]) / totals[p] * 100).quantize(Decimal("0.1")))
                       if totals[p] else None)} for p, y in zip(years, years[1:])]
            result["year_over_year"] = change
            text += "; year-over-year change: " + (", ".join(f"{c['year']} {c['change_pct']}%" for c in change if c["change_pct"]) or "needs at least two years of data")
            if len(years) < 2:
                limits.append("Year-over-year needs data from at least two years.")
        text += "."
    elif intent in {"anomalies", "unusual_months"}:
        found = anomaly.detect(store, dataset, profile, amount_column=plan.get("measure"), date_column=plan.get("date_column"))
        flags = [f for f in found["flags"] if intent == "anomalies" or f["method"] == "monthly_total_modified_z"]
        result = {"kind": "findings", "flags": flags, "methods": found["methods"], "policy": found["policy"], "counts": found["counts"]}
        if intent == "unusual_months" and not flags:
            note = next((m.get("reason") for m in found["methods"] if m["method"] == "monthly_total_modified_z" and not m.get("applied")), None)
            text = note or "No month stood out from the others by the monthly total test."
        else:
            text = (f"Found **{len(flags)}** item(s) to review: " + "; ".join(f"{f['detail']}" for f in flags[:6])) if flags else "No anomalies were flagged by the methods used."
        limits.append(found["policy"])
    elif intent == "duplicates":
        issues = quality.detect(store, dataset, profile)
        dup = [i for i in issues["issues"] if i["code"] == "duplicate_rows"]
        ids = [c for c in profile["columns"] if "identifier" in _roles(c) and c["uniqueness"] < 1.0 and c["count"]]
        result = {"kind": "findings", "duplicate_rows": dup[0] if dup else None,
                  "repeated_identifiers": [{"column": c["name"], "distinct": c["distinct"], "rows": c["count"]} for c in ids]}
        text = (f"**{dup[0]['count']:,}** rows repeat exactly (ignoring case and spacing), for example rows "
                f"{', '.join(map(str, dup[0]['rows'][:6]))}." if dup else "No rows repeat exactly.")
        for c in ids:
            text += f" '{c['name']}' has {c['count'] - c['distinct']:,} repeated value(s)."
        limits.append("A repeat is not necessarily an error; nothing was removed.")
    elif intent == "missing":
        rows = [{"column": c["name"], "missing": c["missing"], "missing_pct": c["missing_pct"]} for c in profile["columns"] if c["missing"]]
        result = {"kind": "table", "columns": ["Column", "Missing", "Missing %"], "rows": [[r["column"], r["missing"], r["missing_pct"]] for r in rows],
                  "row_count": len(rows), "shown": len(rows)}
        text = (f"{len(rows)} of {len(profile['columns'])} columns have missing values; the largest gap is "
                f"**{max(rows, key=lambda r: r['missing'])['column']}**." if rows else "No column has missing values.")
    elif intent == "budget_variance":
        actual, budget = plan["actual"], plan["budget"]
        steps = flt + [{"op": "group_aggregate", "params": {"group_by": plan.get("group_by") or [], "aggregations": [
            {"column": actual, "function": "sum", "alias": "Actual"}, {"column": budget, "function": "sum", "alias": "Budget"}]}},
            {"op": "derive", "params": {"name": "Variance (Actual - Budget)", "expression": {"op": "sub", "args": [{"col": "Actual"}, {"col": "Budget"}]}}},
            {"op": "derive", "params": {"name": "Variance %", "expression": {"op": "mul", "args": [{"op": "div", "args": [
                {"col": "Variance (Actual - Budget)"}, {"col": "Budget"}]}, {"const": 100}]}}}]
        result = table(steps, "Actual vs budget")
        text = f"Compared **{actual}** with **{budget}**" + (f" by {plan['group_by'][0]}" if plan.get("group_by") else "") + "; variance is actual minus budget."
        limits.append("Variance % is blank where the budget is zero.")
    elif intent in {"summary", "profile"}:
        d = profile["dataset"]
        cols = [{"name": c["name"], "type": c["inferred_type"], "missing": c["missing"], "distinct": c["distinct"], "roles": [r["role"] for r in c["roles"]]}
                for c in profile["columns"]]
        top = []
        for c in profile["columns"]:
            if "amount" in _roles(c) and c.get("numeric"):
                top.append({"column": c["name"], "total": c["numeric"]["sum"], "min": c["numeric"]["min"], "max": c["numeric"]["max"],
                            "mean": c["numeric"]["mean"]})
        result = {"kind": "summary", "rows": profile["rows"], "columns": cols, "amount_columns": top, "quality": d["quality"],
                  "duplicate_rows": d["duplicate_rows"], "candidate_keys": d["candidate_keys"]}
        text = (f"**{dataset['name']}** has **{profile['rows']:,}** rows and **{len(cols)}** columns. Data quality score "
                f"**{d['quality']['score']}/100** (see the formula in the result). " +
                " ".join(f"{t['column']} totals {_fmt(Decimal(t['total']))}." for t in top[:3]))
        if d["duplicate_rows"]:
            text += f" {d['duplicate_rows']:,} rows repeat exactly."
        limits += d["quality"]["limitations"][:1]
    elif intent == "clean":
        found = quality.detect(store, dataset, profile)
        proposal = quality.propose(store, dataset, profile, found)
        proposal_id = store.save_proposal(dataset["id"], engagement_id, proposal, user_id)
        result = {"kind": "cleaning_proposal", "proposal_id": proposal_id, "items": proposal["items"], "counts": proposal["counts"],
                  "policy": proposal["policy"]}
        text = (f"I found **{len(proposal['items'])}** possible cleaning steps ({proposal['counts']['need_decision']} need your choice). "
                "**Nothing has been changed.** Tell me which to apply, for example: apply all safe steps (trim spaces), "
                "or choose a policy for duplicates.")
    else:
        raise Clarify(f"'{intent}' needs more than one file or more detail. Which files should I use?")
    return {"result": result, "checks": checks, "text": text, "limitations": limits, "assumptions": plan.get("assumptions", []),
            "sources": sources, "derived_dataset_id": derived_id}
