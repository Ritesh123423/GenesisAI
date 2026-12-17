"""GST reconciliations, ported from the GST Audit Suite reference tool (rules, tolerances, labels).

1. GSTR-1 against GSTR-3B, per GSTIN and month (``reconcile_1_vs_3b``).
2. GSTR-2B against the purchase register, invoice by invoice (``reconcile_invoices``).

Ported: the join, comparable-figure rules, tolerances, status and label rules, invoice-number and GSTIN key variants,
credit/debit note handling, strictest-first passes and the scoring that gives Absolute Match, Potential Match and Mismatch.
Not ported: PDF intake of portal returns, GSTR-2A, split-invoice netting, the keying-error and stolen-slot passes, company-GSTIN
scoring, vendor/registration dashboards and GSTR-1 amendment breakdowns. Amounts are exact decimals, not floats.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Iterable

TOLERANCE_TAX = Decimal(2)       # GSTR-1 vs 3B, rupees (RECON_TOLERANCE.tax)
TOLERANCE_TAXABLE = Decimal(2)   # GSTR-1 vs 3B, rupees (RECON_TOLERANCE.taxable)
TOLERANCE_INVOICE = Decimal(10)  # invoice matching rounding tolerance (PR2B_TOL_RS)
STATUSES = ("Matched", "Tax Matched - Taxable Difference", "Mismatch", "Missing GSTR-1")
STATE_CODES = {
    "01": "Jammu & Kashmir", "02": "Himachal Pradesh", "03": "Punjab", "04": "Chandigarh", "05": "Uttarakhand", "06": "Haryana",
    "07": "Delhi", "08": "Rajasthan", "09": "Uttar Pradesh", "10": "Bihar", "11": "Sikkim", "12": "Arunachal Pradesh", "13": "Nagaland",
    "14": "Manipur", "15": "Mizoram", "16": "Tripura", "17": "Meghalaya", "18": "Assam", "19": "West Bengal", "20": "Jharkhand",
    "21": "Odisha", "22": "Chhattisgarh", "23": "Madhya Pradesh", "24": "Gujarat", "26": "Dadra & Nagar Haveli and Daman & Diu",
    "27": "Maharashtra", "29": "Karnataka", "30": "Goa", "31": "Lakshadweep", "32": "Kerala", "33": "Tamil Nadu", "34": "Puducherry",
    "35": "Andaman & Nicobar Islands", "36": "Telangana", "37": "Andhra Pradesh", "38": "Ladakh", "97": "Other Territory"}
MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
ZERO = Decimal(0)


def money(value: Any) -> Decimal:
    if value is None or value == "":
        return ZERO
    if isinstance(value, Decimal):
        return value
    text = str(value).strip().replace(",", "").replace("₹", "")
    if text in {"", "-", "--", "nan", "None"}:
        return ZERO
    negative = text.startswith("(") and text.endswith(")")
    try:
        number = Decimal(text.strip("()"))
    except Exception:
        return ZERO
    return -number if negative else number


# ------------------------------------------------------------------ periods and keys

def parse_period(value: Any) -> str | None:
    """A return period as ``YYYY-MM``, or None. Accepts dates, "Apr 2025", "04-2025", "042025", "2025-04"."""
    if isinstance(value, (datetime, date)):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value or "").strip()
    if not text:
        return None
    m = re.fullmatch(r"(\d{4})[-/ ](\d{1,2})(?:[-/ ]\d{1,2})?", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    m = re.fullmatch(r"0?(\d{1,2})[-/ ]?(\d{4})", text)
    if m and 1 <= int(m.group(1)) <= 12:
        return f"{int(m.group(2)):04d}-{int(m.group(1)):02d}"
    m = re.fullmatch(r"([A-Za-z]{3})[A-Za-z]*[-/ ,]*'?(\d{2}|\d{4})", text)
    if m and m.group(1).lower() in MONTHS:
        year = int(m.group(2)) + (2000 if len(m.group(2)) == 2 else 0)
        return f"{year:04d}-{MONTHS[m.group(1).lower()]:02d}"
    return None


def period_label(period: str | None) -> str:
    if not period:
        return ""
    year, month = period.split("-")
    return f"{list(MONTHS)[int(month) - 1].title()} {year}"


def strip_punct(value: Any) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _strip_fy(value: str) -> str:
    def consecutive(a: str, b: str) -> bool:
        return (int(a[-2:]) + 1) % 100 == int(b[-2:]) % 100
    text = str(value or "").upper()
    text = re.sub(r"FY\s?\d{4}\s*-\s*\d{2,4}", "", text)
    text = re.sub(r"\b((?:19|20)\d{2})\s*-\s*((?:19|20)?\d{2})\b", lambda m: "" if consecutive(m.group(1), m.group(2)) else m.group(0), text)
    return re.sub(r"\b(\d{2})\s*-\s*(\d{2})\b", lambda m: "" if consecutive(m.group(1), m.group(2)) else m.group(0), text)


def _tokens(value: str) -> list[str]:
    return [t for t in re.split(r"[^A-Z0-9]+", str(value or "").upper()) if t]


def _norm_tokens(value: str) -> list[str]:
    return [(t.lstrip("0") or "0") if t.isdigit() else t for t in _tokens(_strip_fy(value))]


def _one_token_away(short: list[str], long: list[str]) -> bool:
    if len(long) - len(short) != 1:
        return False
    i = 0
    for token in long:
        if i < len(short) and short[i] == token:
            i += 1
    return i == len(short)


def _invoice_fy(value: str) -> str:
    text = str(value or "").upper()
    for pattern in (r"FY\s?(\d{4})\s*-\s*(\d{2,4})", r"\b((?:19|20)\d{2})\s*-\s*((?:19|20)?\d{2})\b", r"\b(\d{2})\s*-\s*(\d{2})\b"):
        m = re.search(pattern, text)
        if m and (int(m.group(1)[-2:]) + 1) % 100 == int(m.group(2)[-2:]) % 100:
            return m.group(1)[-2:] + m.group(2)[-2:]
    return ""


def invoice_keys(number: Any) -> dict[str, Any]:
    raw = str(number or "").upper().strip()
    toks = _norm_tokens(raw)
    return {"raw": raw, "punct": strip_punct(raw), "noFY": strip_punct(_strip_fy(raw)), "norm": "".join(toks), "tokens": toks, "fy": _invoice_fy(raw)}


_PAN = re.compile(r"^[A-Z]{5}\d{4}[A-Z]$")


def gstin_keys(gstin: Any) -> dict[str, str]:
    g = str(gstin or "").upper().strip()
    return {"full": g, "mod": g[:12], "pan": g if _PAN.match(g) else g[2:12]}


def doc_class(kind: Any) -> str:
    text = str(kind or "").strip()
    if re.search(r"^c\.?\s*n\.?$|\bcr\.?\s*note\b|\bcr\.?\s*memo\b|\bcredit\s*note\b|\bcredit\s*memo\b|^credit$", text, re.I):
        return "CN"
    if re.search(r"^d\.?\s*n\.?$|\bdr\.?\s*note\b|\bdr\.?\s*memo\b|\bdebit\s*note\b|\bdebit\s*memo\b|^debit$", text, re.I):
        return "DN"
    return "INV"


def _bucket(kind: Any) -> str:
    return "NOTE" if doc_class(kind) in {"CN", "DN"} else "INV"


# ------------------------------------------------------------------ GSTR-1 vs GSTR-3B

@dataclass
class ReturnRow:
    gstin: str
    period: str
    taxable: Decimal = ZERO
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    zero_taxable: Decimal = ZERO
    zero_igst: Decimal = ZERO
    zero_cgst: Decimal = ZERO
    zero_sgst: Decimal = ZERO
    exempt: Decimal = ZERO
    source: str = ""
    rows: list[int] = field(default_factory=list)


def status_of(d_tax: Decimal, d_taxable: Decimal, has_gstr1: bool) -> str:
    """The reference tool's four outcomes, in its order of evaluation."""
    if not has_gstr1:
        return "Missing GSTR-1"
    tax_ok, taxable_ok = abs(d_tax) <= TOLERANCE_TAX, abs(d_taxable) <= TOLERANCE_TAXABLE
    if tax_ok and taxable_ok:
        return "Matched"
    return "Tax Matched - Taxable Difference" if tax_ok else "Mismatch"


def reconcile_1_vs_3b(gstr3b: Iterable[ReturnRow], gstr1: Iterable[ReturnRow]) -> list[dict[str, Any]]:
    """One row per GSTR-3B return, joined to GSTR-1 on GSTIN and period.

    3B comparable tax is table 3.1(a) plus 3.1(b) (zero-rated); 3B comparable taxable value is 3.1(a) + 3.1(b) + 3.1(c) (exempt).
    """
    g1 = {(r.gstin, r.period): r for r in gstr1}
    out = []
    for r in sorted(gstr3b, key=lambda x: (x.period, x.gstin)):
        g = g1.get((r.gstin, r.period))
        b_igst, b_cgst, b_sgst = r.igst + r.zero_igst, r.cgst + r.zero_cgst, r.sgst + r.zero_sgst
        b_taxable = r.taxable + r.zero_taxable + r.exempt
        o = {"taxable": g.taxable if g else ZERO, "igst": g.igst if g else ZERO, "cgst": g.cgst if g else ZERO, "sgst": g.sgst if g else ZERO}
        d_tax = (o["igst"] + o["cgst"] + o["sgst"]) - (b_igst + b_cgst + b_sgst)
        d_taxable = o["taxable"] - b_taxable
        out.append({
            "gstin": r.gstin, "state": STATE_CODES.get(r.gstin[:2], r.gstin[:2]), "period": r.period, "month": period_label(r.period),
            "b3": {"taxable": b_taxable, "igst": b_igst, "cgst": b_cgst, "sgst": b_sgst}, "g1": o if g else None,
            "d_taxable": d_taxable if g else None, "d_tax": d_tax if g else None, "has_gstr1": bool(g),
            "status": status_of(d_tax, d_taxable, bool(g)), "rows_3b": r.rows, "rows_g1": g.rows if g else []})
    return out


def summary_1_vs_3b(rows: list[dict[str, Any]], gstr1_loaded: int) -> dict[str, Any]:
    counts = {s: sum(r["status"] == s for r in rows) for s in STATUSES}
    unmatched_g1 = gstr1_loaded - sum(r["has_gstr1"] for r in rows)
    return {"returns": len(rows), "gstr1_loaded": gstr1_loaded, "counts": counts, "gstr1_without_3b": max(0, unmatched_g1),
            "tolerance": {"tax": str(TOLERANCE_TAX), "taxable": str(TOLERANCE_TAXABLE)}}


# ------------------------------------------------------------------ invoice matching

@dataclass
class Invoice:
    id: int
    gstin: str
    name: str
    number: str
    date: date | None
    kind: str = ""
    taxable: Decimal = ZERO
    igst: Decimal = ZERO
    cgst: Decimal = ZERO
    sgst: Decimal = ZERO
    cess: Decimal = ZERO
    period: str | None = None
    rcm: str = ""
    itc: str = ""
    reason: str = ""
    source_row: int | None = None
    sheet: str = ""
    keys: dict[str, Any] = field(default_factory=dict)
    gkeys: dict[str, str] = field(default_factory=dict)
    matched: bool = False

    def __post_init__(self) -> None:
        self.keys = invoice_keys(self.number)
        self.gkeys = gstin_keys(self.gstin)

    def signed(self, name: str) -> Decimal:
        value = getattr(self, name)
        return -abs(value) if doc_class(self.kind) == "CN" and "/" not in str(self.kind) else value

    @property
    def total_tax(self) -> Decimal:
        return self.igst + self.cgst + self.sgst + self.cess


def _fy_of(d: date | None) -> str:
    if not d:
        return ""
    start = d.year if d.month >= 4 else d.year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def _within(diff: Decimal) -> bool:
    return abs(diff) <= TOLERANCE_INVOICE + Decimal("0.005")


def _date_score(b: Invoice, g: Invoice) -> int:
    if b.date and g.date and b.date == g.date:
        return 0
    if b.date and g.period and f"{b.date.year:04d}-{b.date.month:02d}" == g.period:
        return 0  # the supplier filed it in the month the invoice is dated
    if b.date and g.date and (b.date.year, b.date.month) == (g.date.year, g.date.month):
        return 0
    if b.date and g.date and _fy_of(b.date) == _fy_of(g.date):
        return 1
    return 1 if not b.date or not g.date else 2


def _fy_conflict(a: Invoice, b: Invoice) -> bool:
    return bool(a.keys["fy"] and b.keys["fy"] and a.keys["fy"] != b.keys["fy"])


def score_pair(b: Invoice, g: Invoice, matched_on: str, taxable_reliable: bool) -> dict[str, Any]:
    book_tax, g_tax = _signed_total(b), _signed_total(g)
    tax_diff = abs(book_tax - g_tax)
    comp_diff = abs(b.signed("igst") - g.signed("igst")) + abs(b.signed("cgst") - g.signed("cgst")) + abs(b.signed("sgst") - g.signed("sgst"))
    tax = 0 if _within(tax_diff) and _within(comp_diff) else 2
    taxable = 1 if taxable_reliable and tax == 0 and not _within(b.signed("taxable") - g.signed("taxable")) else 0
    kind = 0 if doc_class(b.kind) == doc_class(g.kind) else 2
    dated = _date_score(b, g)
    if b.keys["raw"] == g.keys["raw"]:
        inv = 0
    elif b.keys["noFY"] == g.keys["noFY"] or b.keys["norm"] == g.keys["norm"] or b.keys["punct"] == g.keys["punct"] or "oneToken" in matched_on:
        inv = 1
    else:
        inv = 2
    if b.gstin == g.gstin:
        gst = 0
    elif not b.gstin or b.gkeys["mod"] == g.gkeys["mod"]:
        gst = 1
    else:
        gst = 2
    top = max(tax, taxable, kind, dated, inv, gst)
    label = "Mismatch" if tax == 2 else "Absolute Match" if top == 0 else "Potential Match"
    return {"tax": tax, "taxable": taxable, "type": kind, "date": dated, "invoice": inv, "gstin": gst, "label": label, "diff": tax_diff}


def _signed_total(i: Invoice) -> Decimal:
    return -abs(i.total_tax) if doc_class(i.kind) == "CN" and "/" not in str(i.kind) else i.total_tax


GSTIN_LABEL = {"full": "Exact GSTIN", "mod": "GSTIN (first 12 characters)", "pan": "PAN only (GSTIN branch/checksum ignored)", "none": "No supplier GSTIN in Books"}
INVOICE_LABEL = {"raw": "exact invoice number", "punct": "invoice number ignoring punctuation", "noFY": "invoice number ignoring FY reference",
                 "norm": "invoice number ignoring punctuation, leading zeros and FY reference",
                 "oneToken": "invoice number matches except for one extra word/segment"}


def reason_text(b: Invoice, g: Invoice, s: dict[str, Any], source: str) -> str:
    parts = []
    if s["tax"] == 2:
        parts.append(f"Tax differs: Books {_signed_total(b):,.2f} against {source} {_signed_total(g):,.2f} (difference {s['diff']:,.2f}, tolerance {TOLERANCE_INVOICE}).")
    elif s["label"] == "Absolute Match":
        parts.append("Tax, invoice number, GSTIN, type and date agree.")
    else:
        parts.append("Tax agrees within the rounding tolerance.")
    if s["taxable"]:
        parts.append(f"Taxable value differs: Books {b.signed('taxable'):,.2f} against {source} {g.signed('taxable'):,.2f}.")
    if s["invoice"]:
        parts.append(f"Invoice number is not identical (Books {b.number} against {source} {g.number}).")
    if s["gstin"]:
        parts.append("Supplier GSTIN is blank in Books." if not b.gstin else f"Supplier GSTIN differs ({b.gstin} against {g.gstin}).")
    if s["type"]:
        parts.append(f"Document type differs ({doc_class(b.kind)} against {doc_class(g.kind)}).")
    if s["date"]:
        parts.append("Invoice dates are in different months." if s["date"] == 1 and b.date and g.date else "An invoice date is missing or in a different financial year.")
    if g.rcm and g.rcm.upper().startswith("Y"):
        parts.append("Reverse charge supply: the tax is paid in cash by the recipient and claimed as ITC after payment.")
    return " ".join(parts)


def reconcile_invoices(books: list[Invoice], g2b: list[Invoice], taxable_reliable: bool = True, source: str = "GSTR-2B") -> dict[str, Any]:
    """Pair purchase-register lines with GSTR-2B lines, strictest rule first, one pair per line on each side."""
    pairs: list[dict[str, Any]] = []
    passes = [("full", "raw"), ("full", "punct"), ("full", "noFY"), ("full", "norm"), ("mod", "norm"), ("pan", "norm")]

    def take(b: Invoice, g: Invoice, gk: str, ik: str) -> None:
        b.matched = g.matched = True
        matched_on = f"{GSTIN_LABEL[gk]} + {INVOICE_LABEL.get(ik, ik)}"
        s = score_pair(b, g, ik, taxable_reliable)
        pairs.append({"b": b, "g": g, "scores": s, "label": s["label"], "matched_on": matched_on, "diff": s["diff"],
                      "reason": reason_text(b, g, s, source)})

    for gk, ik in passes:
        index: dict[tuple[str, str, str], list[Invoice]] = {}
        for g in g2b:
            if not g.matched and g.gkeys[gk] and g.keys[ik]:
                index.setdefault((g.gkeys[gk], g.keys[ik], _bucket(g.kind)), []).append(g)
        for b in books:
            if b.matched or not b.gkeys[gk] or not b.keys[ik]:
                continue
            candidates = [g for g in index.get((b.gkeys[gk], b.keys[ik], _bucket(b.kind)), []) if not g.matched and not _fy_conflict(b, g)]
            if candidates:
                best = min(candidates, key=lambda g: (abs(_signed_total(b) - _signed_total(g)), g.id))
                take(b, best, gk, ik)
    # one extra or missing word in the invoice number, same supplier GSTIN
    by_gstin: dict[str, list[Invoice]] = {}
    for g in g2b:
        if not g.matched:
            by_gstin.setdefault(g.gkeys["full"], []).append(g)
    for b in books:
        if b.matched or not b.gstin:
            continue
        near = [g for g in by_gstin.get(b.gkeys["full"], []) if not g.matched and _bucket(g.kind) == _bucket(b.kind) and not _fy_conflict(b, g)
                and (_one_token_away(b.keys["tokens"], g.keys["tokens"]) or _one_token_away(g.keys["tokens"], b.keys["tokens"]))]
        if len(near) == 1:
            take(b, near[0], "full", "oneToken")
    # Books lines with no supplier GSTIN: invoice number and amount must both agree, and only one candidate may exist
    for b in books:
        if b.matched or b.gstin:
            continue
        near = [g for g in g2b if not g.matched and g.keys["norm"] == b.keys["norm"] and b.keys["norm"] and _bucket(g.kind) == _bucket(b.kind)
                and _within(_signed_total(b) - _signed_total(g)) and not _fy_conflict(b, g)]
        if len(near) == 1:
            take(b, near[0], "none", "norm")
    order = {"Absolute Match": 0, "Potential Match": 1, "Mismatch": 2}
    pairs.sort(key=lambda p: (order[p["label"]], -p["diff"] if p["label"] == "Mismatch" else 0, p["b"].id))
    books_only = [b for b in books if not b.matched]
    g_only = [g for g in g2b if not g.matched]
    counts = {"Absolute Match": 0, "Potential Match": 0, "Mismatch": 0}
    for p in pairs:
        counts[p["label"]] += 1
    return {"pairs": pairs, "books_only": books_only, "g2b_only": g_only, "counts": counts, "source": source,
            "totals": {"books_tax": sum((_signed_total(b) for b in books), ZERO), "g2b_tax": sum((_signed_total(g) for g in g2b), ZERO),
                       "books_only_tax": sum((_signed_total(b) for b in books_only), ZERO), "g2b_only_tax": sum((_signed_total(g) for g in g_only), ZERO),
                       "books_lines": len(books), "g2b_lines": len(g2b)}, "tolerance": str(TOLERANCE_INVOICE)}


def vendor_summary(result: dict[str, Any]) -> list[dict[str, Any]]:
    """One row per supplier GSTIN: Books and 2B tax, difference and line counts (the reference tool's vendor view)."""
    rows: dict[str, dict[str, Any]] = {}

    def row(gstin: str, name: str) -> dict[str, Any]:
        return rows.setdefault(gstin or "(no GSTIN)", {"gstin": gstin or "(no GSTIN)", "name": name, "books_tax": ZERO, "g2b_tax": ZERO, "pairs": 0,
                                                       "mismatch": 0, "books_only": 0, "g2b_only": 0})
    for p in result["pairs"]:
        r = row(p["g"].gstin or p["b"].gstin, p["g"].name or p["b"].name)
        r["books_tax"] += _signed_total(p["b"]); r["g2b_tax"] += _signed_total(p["g"]); r["pairs"] += 1; r["mismatch"] += p["label"] == "Mismatch"
    for b in result["books_only"]:
        r = row(b.gstin, b.name); r["books_tax"] += _signed_total(b); r["books_only"] += 1
    for g in result["g2b_only"]:
        r = row(g.gstin, g.name); r["g2b_tax"] += _signed_total(g); r["g2b_only"] += 1
    for r in rows.values():
        r["difference"] = r["books_tax"] - r["g2b_tax"]
    return sorted(rows.values(), key=lambda r: -abs(r["difference"]))
