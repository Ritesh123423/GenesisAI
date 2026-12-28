"""Financial statement intelligence: what the statements are, under which framework, how the face links to the
notes, how each line moved, and what drives the movement.

Nothing here knows a client, an account name list or a note numbering. Statements are recognised from their own
captions and lines; notes are found by the note references on the face and by figures that agree; lines are
found by meaning (fuzzy wording), and anything that cannot be found is reported as missing, never assumed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from audit_agent.workpapers.readers import Inputs, Line, Statement, match, words

# ------------------------------------------------------------------------------------------- recognition
KINDS = [
    ("balance_sheet", r"balance\s*sheet|statement\s+of\s+financial\s+position|statement\s+of\s+assets\s+and\s+liabilities"),
    ("profit_and_loss", r"profit\s+(and|&)\s+loss|income\s+statement|statement\s+of\s+(comprehensive\s+)?income|"
                        r"statement\s+of\s+operations|income\s+and\s+expenditure"),
    ("cash_flow", r"cash\s*flows?"),
    ("changes_in_equity", r"changes\s+in\s+equity"),
    ("notes", r"notes?\s+(to|forming\s+part)"),
]

# Framework indicators: (framework, pattern, weight). The words are what the frameworks themselves require
# statements to say; a match is evidence, not proof, and the result says how sure it is.
FRAMEWORK_SIGNS = [
    ("Ind AS", r"\bInd\s*AS\b", 3), ("Ind AS", r"other\s+comprehensive\s+income", 1),
    ("Ind AS", r"schedule\s+iii|division\s+ii", 2), ("Ind AS", r"₹|\bINR\b|\bcrores?\b|\blakhs?\b", 0.5),
    ("IFRS", r"\bIFRS\b|\bIAS\s*\d", 3), ("IFRS", r"statement\s+of\s+financial\s+position", 1),
    ("NFRS", r"\bNFRS\b|nepal\s+financial\s+reporting", 3), ("NFRS", r"\bNPR\b|\bnepal\b|\bICAN\b", 1.5),
    ("Indian GAAP (AS)", r"\baccounting\s+standards?\s+(?:\(AS\)|\d)|companies\s+\(accounting\s+standards\)", 3),
    ("Indian GAAP (AS)", r"reserves\s+and\s+surplus|\bschedule\s+vi\b", 1),
    ("US GAAP", r"\bUS\s+GAAP\b|\bASC\s+\d{3}\b", 3),
]

CURRENCY_SIGNS = [("INR", r"₹|\bINR\b|\brs\.?\b|\brupees?\b"), ("NPR", r"\bNPR\b|\bnepalese\s+rupees?\b"),
                  ("USD", r"\bUSD\b|US\s*\$"), ("EUR", r"€|\bEUR\b"), ("GBP", r"£|\bGBP\b")]


def statement_kind(s: Statement) -> str:
    text = f"{s.caption} {s.name}"
    for kind, pattern in KINDS[:4]:
        if re.search(pattern, text, re.I) and not re.search(r"notes?\s+(to|forming)", s.caption, re.I):
            return kind
    if re.search(KINDS[4][1], text, re.I) or re.match(r"\s*(note|n)\s*\d", s.name, re.I):
        return "notes"
    names = {"bs": "balance_sheet", "pl": "profit_and_loss", "p&l": "profit_and_loss", "pnl": "profit_and_loss",
             "cfs": "cash_flow", "cf": "cash_flow", "socie": "changes_in_equity"}
    return names.get(re.sub(r"[\s\d()]+$", "", s.name.strip().casefold()), "schedule")


def _all_text(data: Inputs, rows: int = 400) -> str:
    parts = []
    for grid in data.sheets.values():
        for row in grid[:rows]:
            parts.extend(str(v) for v in row if isinstance(v, str))
    return "\n".join(parts)


def framework(data: Inputs) -> dict[str, Any]:
    text = _all_text(data)
    scores: dict[str, float] = {}
    evidence: dict[str, list[str]] = {}
    for name, pattern, weight in FRAMEWORK_SIGNS:
        hits = re.findall(pattern, text, re.I)
        if hits:
            scores[name] = scores.get(name, 0) + weight * min(len(hits), 3) / 1.5
            evidence.setdefault(name, []).append(f"“{hits[0] if isinstance(hits[0], str) else hits[0][0]}” ×{len(hits)}")
    if not scores:
        return {"framework": None, "confidence": "none", "uncertain": True, "evidence": [],
                "note": "No wording in the files names or implies a reporting framework. Please say which applies."}
    ranked = sorted(scores.items(), key=lambda x: -x[1])
    best, score = ranked[0]
    runner = ranked[1][1] if len(ranked) > 1 else 0
    confidence = "high" if score >= 4 and score >= 2 * runner else "medium" if score >= 2 and score > runner else "low"
    out = {"framework": best, "confidence": confidence, "uncertain": confidence != "high",
           "evidence": evidence[best], "alternatives": [n for n, _ in ranked[1:3]]}
    if confidence != "high":
        out["note"] = (f"{best} is the likeliest framework from the wording, but this is not certain. "
                       "Please confirm the framework before relying on framework-specific checks.")
    return out


def currency(data: Inputs) -> dict[str, Any]:
    text = _all_text(data, rows=12)
    for code, pattern in CURRENCY_SIGNS:
        if re.search(pattern, text, re.I):
            unit = next((s.unit for s in data.statements if s.unit), "")
            return {"currency": code, "unit": unit}
    return {"currency": None, "unit": ""}


# --------------------------------------------------------------------------------------------- the face
@dataclass
class FaceLine:
    statement: str
    kind: str
    label: str
    section: str
    note: str
    current: float | None
    previous: float | None
    ref_current: str
    ref_previous: str
    is_total: bool

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _is_total(label: str) -> bool:
    return bool(re.match(r"^\W*(?:[ivxl]+\.|\d+\.|\(?[a-z0-9]{1,4}\))?\s*(total|net|sub[\s-]*total|grand\s+total)\b",
                         label, re.I)) or bool(
        re.search(r"\bprofit\b.*\b(before|after|for the)\b|\bloss\b.*\bfor the\b|\bearnings per share\b", label, re.I))


def clean_label(label: str) -> str:
    """One copy of a label that merged cells repeated ("Total assets Total assets" -> "Total assets")."""
    parts = label.split()
    for k in range(1, len(parts) // 2 + 1):
        if len(parts) % k == 0 and parts == parts[:k] * (len(parts) // k):
            return " ".join(parts[:k])
    return label


def face(s: Statement, kind: str) -> list[FaceLine]:
    out = []
    for line in s.lines:
        cy, py = line.values.get(s.current), line.values.get(s.previous)
        if cy is None and py is None:
            continue
        out.append(FaceLine(s.name, kind, clean_label(line.label), line.section, str(line.note or "").strip(),
                            None if cy is None else float(cy), None if py is None else float(py),
                            getattr(cy, "src", ""), getattr(py, "src", ""), _is_total(line.label)))
    return out


def _note_numbers(text: str) -> set[str]:
    """Note numbers a sheet name or note reference carries: "Note 9 ONCA N 10 Invest" -> {9, 10}; "26(A)" -> {26}."""
    cleaned = re.sub(r"\(\s*\d+\s*\)\s*$", "", str(text))
    return {n.lstrip("0") or "0" for n in re.findall(r"(?<![\d.])(\d{1,3})(?:\.\d+)?(?!\d)", cleaned)}


def note_map(data: Inputs, primary: list[tuple[Statement, str]]) -> list[dict[str, Any]]:
    """For each face line with a figure: the note it cites, where that note is, and where its figures are supported."""
    sheets = [(src, name) for (src, name) in data.sheets]
    out = []
    for s, kind in primary:
        for fl in face(s, kind):
            if fl.is_total:
                continue
            entry: dict[str, Any] = {"statement": s.name, "line": fl.label, "section": fl.section, "note": fl.note, "note_sheets": [],
                                     "supported_at": [], "status": ""}
            numbers = _note_numbers(fl.note) if fl.note else set()
            if numbers:
                entry["note_sheets"] = [f"{src} › {name.strip()}" for src, name in sheets
                                        if name != s.name and numbers & _note_numbers(name)]
            try:
                line = next(l for l in s.lines if clean_label(l.label) == fl.label and l.section == fl.section)
                checks = data.crosscheck(line, statement=s.name)
            except (StopIteration, KeyError):
                checks = []
            entry["supported_at"] = [{"where": c["where"], "period": c["period"], "found": float(c["found"])}
                                     for c in checks if c["agrees"]][:6]
            entry["discrepancies"] = [{"where": c["where"], "period": c["period"], "statement": float(c["statement"]),
                                       "found": float(c["found"])} for c in checks if c.get("discrepancy")][:4]
            if not entry["supported_at"] and fl.current:
                entry["supported_at"] = _figure_in_sheets(data, entry["note_sheets"], fl)
            supported_periods = {c["period"] for c in entry["supported_at"]}
            if fl.note and not entry["note_sheets"] and not supported_periods:
                entry["status"] = "note_not_found"
            elif s.current in supported_periods or "current" in supported_periods:
                entry["status"] = "traced"
            elif fl.note or (fl.current or 0) != 0:
                entry["status"] = "not_traced"
            else:
                entry["status"] = "nil"
            out.append(entry)
    return out


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.06, abs(b) * 0.0005)


def _note_rows(data: Inputs, note_sheets: list[str]):
    for key in data.sheets:
        if f"{key[0]} › {key[1].strip()}" in note_sheets:
            yield key, data._all_rows(*key)


def _figure_in_sheets(data: Inputs, note_sheets: list[str], fl: "FaceLine") -> list[dict[str, Any]]:
    """Cells of the cited notes that hold the face figure (to rounding), when no labelled row was matched."""
    found = []
    for _, rows in _note_rows(data, note_sheets):
        for row in rows:
            for n in row.numbers:
                if _close(float(n), fl.current):
                    found.append({"where": n.src, "period": None, "found": float(n), "label": row.label})
    out = []
    for f in found[:3]:
        f["period"] = "current"
        out.append(f)
    return out


def understand(data: Inputs) -> dict[str, Any]:
    statements = [{"name": s.name, "source": s.source, "kind": statement_kind(s), "periods": s.periods[:4],
                   "current": s.current, "previous": s.previous, "unit": s.unit, "lines": len(s.lines)}
                  for s in data.statements]
    primary = primary_statements(data)
    missing = []
    kinds = {k for _, k in primary}
    for wanted in ("balance_sheet", "profit_and_loss"):
        if wanted not in kinds:
            missing.append(f"No {wanted.replace('_', ' ')} was recognised in the files.")
    casting = []
    for s, kind in primary:
        for c in data.casting(s.name):
            if not c["agrees"]:
                casting.append({"statement": s.name, **{k: (float(v) if isinstance(v, float) else v) for k, v in c.items()}})
    return {"entity": data.client, "period": data.period, "framework": framework(data), "currency": currency(data),
            "statements": statements, "primary": [{"name": s.name, "kind": k, "current": s.current,
                                                   "previous": s.previous} for s, k in primary],
            "missing": missing, "casting_differences": casting}


def primary_statements(data: Inputs) -> list[tuple[Statement, str]]:
    """The first statement of each main kind (balance sheet, P&L, cash flow, changes in equity)."""
    seen, out = set(), []
    for s in data.statements:
        kind = statement_kind(s)
        if kind in ("balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity") and kind not in seen \
                and len(s.periods) >= 2:
            seen.add(kind)
            out.append((s, kind))
    return out


# ------------------------------------------------------------------------------------------- variance
@dataclass
class VarianceSettings:
    pct_threshold: float = 10.0       # a movement of at least this % ...
    base_share: float = 0.5           # ... and at least this % of the statement's base (total assets / revenue)
    abs_threshold: float | None = None  # or a fixed amount the user gives (materiality)


def _base(lines: list[FaceLine], kind: str) -> tuple[FaceLine | None, str]:
    patterns = {"balance_sheet": [r"^\W*total\s+assets\b", r"^\W*total\s+equity\s+and\s+liabilities"],
                "profit_and_loss": [r"revenue\s+from\s+operations", r"^\W*total\s+(revenue|income)\b", r"\b(revenue|sales|turnover)\b"],
                "cash_flow": [r"net\s+cash.*operating"]}.get(kind, [])
    for pattern in patterns:
        for fl in lines:
            if re.search(pattern, fl.label, re.I) and fl.current:
                return fl, fl.label
    biggest = max(lines, key=lambda f: abs(f.current or 0), default=None)
    return biggest, (biggest.label if biggest else "")


def variances(data: Inputs, settings: VarianceSettings | None = None) -> list[dict[str, Any]]:
    settings = settings or VarianceSettings()
    out = []
    for s, kind in primary_statements(data):
        if kind not in ("balance_sheet", "profit_and_loss"):
            continue
        lines = face(s, kind)
        base, base_label = _base(lines, kind)
        base_cy = abs(base.current or 0) if base else 0
        base_py = abs(base.previous or 0) if base else 0
        threshold = settings.abs_threshold if settings.abs_threshold is not None else base_cy * settings.base_share / 100
        rows = []
        for fl in lines:
            cy, py = fl.current or 0.0, fl.previous or 0.0
            change = cy - py
            pct = None if py == 0 else change / abs(py) * 100
            flags = []
            if py == 0 and cy != 0:
                flags.append("new this year")
            if cy == 0 and py != 0:
                flags.append("nil this year")
            if cy * py < 0:
                flags.append("changed sign")
            significant = abs(change) >= threshold and (pct is None or abs(pct) >= settings.pct_threshold) and change != 0
            rows.append({**fl.as_dict(), "change": round(change, 2), "pct": None if pct is None else round(pct, 2),
                         "share_cy": round(cy / base_cy * 100, 2) if base_cy else None,
                         "share_py": round(py / base_py * 100, 2) if base_py else None,
                         "flags": flags, "significant": significant and not fl.is_total})
        out.append({"statement": s.name, "kind": kind, "current": s.current, "previous": s.previous, "unit": s.unit,
                    "base": base_label, "threshold": round(threshold, 2), "settings": settings.__dict__, "rows": rows})
    return out


# --------------------------------------------------------------------------------------------- ratios
RATIO_LINES = {
    "current_assets": [r"^\W*total\s+current\s+assets", r"^\W*current\s+assets\b"],
    "current_liabilities": [r"^\W*total\s+current\s+liabilities", r"^\W*current\s+liabilities\b"],
    "total_assets": [r"^\W*total\s+assets\b"],
    "equity": [r"^\W*total\s+equity\b(?!\s+and)", r"^\W*(total\s+)?shareholders'?\s+funds", r"^\W*equity\b(?!\s+and)"],
    "borrowings": [r"\bborrowings?\b", r"\bloans?\b"],
    "receivables": [r"\btrade\s+receivables?\b", r"\bsundry\s+debtors\b", r"\bdebtors\b"],
    "inventories": [r"\binventor(y|ies)\b", r"\bstock[\s-]in[\s-]trade\b"],
    "payables": [r"\btrade\s+payables?\b", r"\bsundry\s+creditors\b", r"\bcreditors\b"],
    "cash": [r"\bcash\s+and\s+cash\s+equivalents\b", r"\bcash\s+and\s+bank\b"],
    "revenue": [r"\brevenue\s+from\s+operations\b", r"^\W*total\s+(revenue|income)\b", r"\b(sales|turnover)\b"],
    "profit": [r"\bprofit\b.*\bfor\s+the\s+(year|period)\b", r"\bprofit\s+after\s+tax\b", r"\bnet\s+profit\b"],
    "pbt": [r"\bprofit\b.*\bbefore\s+tax\b"],
    "finance_costs": [r"\bfinance\s+costs?\b", r"\binterest\s+expenses?\b"],
}

RATIOS = [
    ("Current ratio", "current_assets", "current_liabilities", "times"),
    ("Debt to equity", "borrowings", "equity", "times"),
    ("Net profit margin", "profit", "revenue", "%"),
    ("Return on equity", "profit", "equity", "%"),
    ("Receivable days", "receivables", "revenue", "days"),
    ("Payable days", "payables", "revenue", "days"),
    ("Inventory days", "inventories", "revenue", "days"),
    ("Interest cover", "pbt", "finance_costs", "times"),
]


def _find_figure(lines: list[FaceLine], patterns: list[str], want_sum: bool) -> tuple[float, float, list[str], list[str]] | None:
    """The figure of both years and the cells of each."""
    for pattern in patterns:
        hits = [fl for fl in lines if re.search(pattern, fl.label, re.I)]
        if not hits:
            continue
        if want_sum and len(hits) > 1 and not any(h.is_total for h in hits):
            return (sum(h.current or 0 for h in hits), sum(h.previous or 0 for h in hits),
                    [h.ref_current for h in hits], [h.ref_previous for h in hits])
        h = hits[0]
        return (h.current or 0.0, h.previous or 0.0, [h.ref_current], [h.ref_previous])
    return None


def ratios(data: Inputs) -> list[dict[str, Any]]:
    lines = [fl for s, k in primary_statements(data) if k in ("balance_sheet", "profit_and_loss") for fl in face(s, k)]
    found = {key: _find_figure(lines, pats, want_sum=key in ("borrowings",)) for key, pats in RATIO_LINES.items()}
    out = []
    for name, top, bottom, unit in RATIOS:
        a, b = found.get(top), found.get(bottom)
        if not a or not b:
            out.append({"ratio": name, "available": False,
                        "missing": [k.replace("_", " ") for k, v in ((top, a), (bottom, b)) if not v]})
            continue
        factor = 100 if unit == "%" else 365 if unit == "days" else 1
        value = lambda x, y: None if not y else round(x / y * factor, 2)
        cy, py = value(a[0], b[0]), value(a[1], b[1])
        out.append({"ratio": name, "available": True, "unit": unit, "current": cy, "previous": py,
                    "change": None if cy is None or py is None else round(cy - py, 2),
                    "numerator": top, "denominator": bottom, "refs": a[2] + b[2]})
    return out


# --------------------------------------------------------------------------------------- investigation
def drivers(data: Inputs, statement: str, label: str, note_sheets: list[str] | None = None,
            section: str | None = None) -> dict[str, Any]:
    """The note lines behind a face line's movement, largest first, and how much of the movement they explain.

    In the notes the face line cites, a row that holds the face figure for the current year (and, in the same row,
    the previous year's) is the anchor; the rows above it whose figures in those two columns add up to it are its
    components. Only a set that adds up is used, so the drivers are always a true breakdown of the balance;
    otherwise the breakdown is reported as not found."""
    fs = data.statement(statement)
    line = next((l for l in fs.lines if clean_label(l.label) == label and (section is None or l.section == section)),
                None) or fs.line(label)
    cy, py = line.values.get(fs.current), line.values.get(fs.previous)
    if cy is None or float(cy) == 0:
        return {"found": False, "why": "The line has no current-year figure to break down."}
    cy, py = float(cy), float(py or 0)
    for key, rows in _note_rows(data, note_sheets or []):
        for i, row in enumerate(rows):
            cols_cy = [c for c, v in row.cells.items() if (x := _num(v)) is not None and _close(x, cy)]
            if not cols_cy:
                continue
            cols_py = [c for c, v in row.cells.items() if (x := _num(v)) is not None and _close(x, py) and c not in cols_cy]
            for c_cy in cols_cy:
                c_py = next((c for c in cols_py if c > c_cy or len(c) > len(c_cy)), cols_py[0] if cols_py else None)
                if py and c_py is None:
                    continue
                found = _walk_up(rows, i, c_cy, c_py, cy)
                if found:
                    found.sort(key=lambda x: -abs(x["change"]))
                    return {"found": True, "heading": row.heading, "where": row.where,
                            "anchor": f"{row.source} › {row.sheet}!{c_cy}{row.number}", "items": found[:12],
                            "components": len(found), "total_change": round(sum(x["change"] for x in found), 2),
                            "adds_up": True}
    return {"found": False, "why": "No set of rows in the cited notes adds up to the line's figure."}


def _num(v: Any) -> float | None:
    from audit_agent.workpapers.readers import num
    return None if isinstance(v, bool) else num(v)


def _walk_up(rows, i: int, c_cy: str, c_py: str | None, cy: float) -> list[dict[str, Any]] | None:
    total, items = 0.0, []
    for above in reversed(rows[max(0, i - 40): i]):
        value = above.value(c_cy)
        prev = above.value(c_py) if c_py else None
        if value is None and prev is None:
            if items and above.label and not above.numbers:
                continue  # a sub-heading inside the table
            continue
        if value is not None and _close(float(value), cy) and not items:
            continue  # the same figure repeated just above (a carried total)
        total += float(value or 0)
        items.append({"label": clean_label(above.label) or above.heading, "current": float(value or 0),
                      "previous": float(prev or 0), "change": round(float(value or 0) - float(prev or 0), 2),
                      "where": above.where})
        if len(items) >= 2 and _close(total, cy):
            return items
    return None


def related_rows(data: Inputs, label: str, exclude_sheet: str, limit: int = 8) -> list[dict[str, Any]]:
    """Other places in the evidence (trial balance, ledgers, schedules) that mention the line."""
    key = " ".join(w for w in words(label)[:4])
    out = []
    for row in data.search(key, limit=limit * 3):
        if row.sheet.strip() == exclude_sheet.strip() or not row.numbers:
            continue
        if match(label, row.label) < 0.5:
            continue
        out.append({"where": row.where, "label": row.label, "numbers": [float(n) for n in row.numbers[:4]]})
        if len(out) >= limit:
            break
    return out
