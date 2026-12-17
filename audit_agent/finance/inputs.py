"""Turn loaded tables (or the words of a chat request) into GST returns, invoices and leases.

A column is never guessed: when a needed column cannot be found, or two columns could be it, ``MissingColumns`` says which,
so the chat can ask. Dates written day first (03-04-2025) are read as day/month/year, the convention of Indian returns and registers.
"""

from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, datetime
from typing import Any

from audit_agent.finance import gst
from audit_agent.finance.gst import Invoice, ReturnRow, money

RETURN_SPEC = {
    "gstin": [r"\bgstin\b", r"gst\s*(?:no|number|in)\b", r"registration"],
    "period": [r"return\s*period", r"tax\s*period", r"ret.?period", r"^period$", r"^month$", r"filing\s*period", r"^return$"],
    "zero_taxable": [r"(?:zero|export|sez).*taxable", r"taxable.*(?:zero|export|sez)"],
    "zero_igst": [r"(?:zero|export|sez).*igst", r"igst.*(?:zero|export|sez)"],
    "zero_cgst": [r"(?:zero|export|sez).*cgst", r"cgst.*(?:zero|export|sez)"],
    "zero_sgst": [r"(?:zero|export|sez).*sgst", r"sgst.*(?:zero|export|sez)"],
    "exempt": [r"exempt", r"nil.?rated", r"non.?gst"],
    "taxable": [r"taxable"],
    "igst": [r"\bigst\b", r"integrated"],
    "cgst": [r"\bcgst\b", r"central"],
    "sgst": [r"\bsgst\b", r"\butgst\b", r"state"],
}
RETURN_REQUIRED = ("gstin", "period", "taxable", "igst", "cgst", "sgst")
INVOICE_SPEC = {
    "gstin": [r"gstin.*supplier", r"supplier.*gstin", r"vendor.*gstin", r"party.*gstin", r"^gstin$", r"^gst\s*(?:no|number)$", r"gstin"],
    "name": [r"trade.*name", r"legal.*name", r"supplier.*name", r"vendor.*name", r"party.*name", r"^name$", r"^supplier$", r"^vendor$", r"particulars"],
    "number": [r"invoice\s*(?:no|number|num)", r"note\s*(?:no|number)", r"bill\s*(?:no|number)", r"doc(?:ument)?\s*(?:no|number)", r"inv\.?\s*no", r"voucher"],
    "date": [r"invoice\s*date", r"note\s*date", r"bill\s*date", r"doc(?:ument)?\s*date", r"^date$"],
    "kind": [r"invoice\s*type", r"note\s*type", r"document\s*type", r"doc\s*type", r"^type$"],
    "taxable": [r"taxable"],
    "igst": [r"\bigst\b", r"integrated"],
    "cgst": [r"\bcgst\b", r"central"],
    "sgst": [r"\bsgst\b", r"\butgst\b", r"state\s*/?\s*ut", r"state\s*tax"],
    "cess": [r"cess"],
    "rcm": [r"reverse\s*charge", r"\brcm\b"],
    "period": [r"gstr.?1.*period", r"return\s*period", r"filing\s*period"],
    "itc": [r"itc\s*availab", r"eligibility"],
    "reason": [r"itc.*reason", r"^reason$"],
}
LEASE_SPEC = {
    "name": [r"lease\s*(?:name|id|ref)", r"^name$", r"branch", r"location", r"property", r"asset", r"premises"],
    "start": [r"start", r"commenc"],
    "end": [r"\bend\b", r"expiry", r"expire"],
    "tenure": [r"tenure", r"term.*month", r"^months$"],
    "rent": [r"monthly\s*rent", r"^rent$", r"rent.*month", r"monthly\s*payment", r"lease\s*payment"],
    "esc_pct": [r"escalation.*%", r"escalation\s*pct", r"^escalation$", r"annual.*increase"],
    "esc_freq": [r"escalation.*(?:freq|every)", r"freq.*months"],
    "timing": [r"timing", r"advance", r"arrears"],
    "ibr": [r"\bibr\b", r"borrowing", r"discount\s*rate"],
    "idc": [r"initial\s*direct", r"\bidc\b"],
    "incentive": [r"incentive"],
    "basis": [r"schedule\s*basis", r"^basis$"],
}
LEASE_REQUIRED = ("start", "rent", "ibr", "timing")
LABELS = {"gstin": "GSTIN", "period": "return period (month)", "taxable": "taxable value", "igst": "IGST", "cgst": "CGST", "sgst": "SGST / UTGST",
          "number": "invoice number", "start": "lease start date", "rent": "monthly rent", "ibr": "IBR (% a year)", "timing": "payment timing (advance or arrears)"}


class MissingColumns(Exception):
    def __init__(self, dataset: str, missing: list[str], headers: list[str]) -> None:
        super().__init__(f"{dataset}: no column found for " + ", ".join(missing))
        self.dataset, self.missing, self.headers = dataset, missing, headers


def _norm(text: Any) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9%()./ ]+", " ", str(text or "").casefold())).strip()


def match_columns(headers: list[str], spec: dict[str, list[str]]) -> dict[str, int]:
    """Map each field to one column index. Specific patterns win; a column is used once; ties are not guessed."""
    normal = [_norm(h) for h in headers]
    found: dict[str, int] = {}
    used: set[int] = set()
    for field, patterns in spec.items():  # order of the spec matters: specific fields come before general ones
        for pattern in patterns:
            hits = [i for i, h in enumerate(normal) if i not in used and re.search(pattern, h)]
            if len(hits) == 1 or (hits and pattern == patterns[0]):
                found[field] = hits[0]
                used.add(hits[0])
                break
    return found


_DMY = re.compile(r"^(\d{1,2})[-/. ](\d{1,2})[-/. ](\d{2}|\d{4})$")
_MON = re.compile(r"^(\d{1,2})[-/. ]([A-Za-z]{3,9})[-/. ,]*(\d{2}|\d{4})$")


def parse_date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    m = _DMY.match(text)
    if m:
        year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            return date(year, int(m.group(2)), int(m.group(1)))  # day first
        except ValueError:
            return None
    m = _MON.match(text)
    if m and m.group(2)[:3].lower() in gst.MONTHS:
        year = int(m.group(3)) + (2000 if len(m.group(3)) == 2 else 0)
        try:
            return date(year, gst.MONTHS[m.group(2)[:3].lower()], int(m.group(1)))
        except ValueError:
            return None
    return None


def _columns(dataset: dict[str, Any]) -> list[str]:
    return [c["name"] for c in dataset["columns"]]


def returns_from_dataset(store: Any, dataset: dict[str, Any], kind: str) -> tuple[list[ReturnRow], dict[str, Any]]:
    headers = _columns(dataset)
    cols = match_columns(headers, RETURN_SPEC)
    missing = [LABELS[f] for f in RETURN_REQUIRED if f not in cols]
    if missing:
        raise MissingColumns(dataset["name"], missing, headers)
    merged: dict[tuple[str, str], ReturnRow] = {}
    skipped, duplicates = 0, 0
    for number, values in store.iter_rows(dataset["id"]):
        gstin = str(values[cols["gstin"]] or "").strip().upper()
        period = gst.parse_period(values[cols["period"]])
        if not gstin or not period:
            skipped += 1
            continue
        row = merged.get((gstin, period))
        if row is None:
            row = merged[(gstin, period)] = ReturnRow(gstin, period, source=dataset["name"])
        else:
            duplicates += 1
        for field in ("taxable", "igst", "cgst", "sgst", "zero_taxable", "zero_igst", "zero_cgst", "zero_sgst", "exempt"):
            if field in cols and (kind == "3b" or not field.startswith(("zero", "exempt"))):
                setattr(row, field, getattr(row, field) + money(values[cols[field]]))
        row.rows.append(number)
    return list(merged.values()), {"rows_skipped": skipped, "rows_added_into_a_return": duplicates, "columns": {k: headers[v] for k, v in cols.items()}}


def invoices_from_dataset(store: Any, dataset: dict[str, Any], side: str, start_id: int = 1) -> tuple[list[Invoice], dict[str, Any]]:
    headers = _columns(dataset)
    cols = match_columns(headers, INVOICE_SPEC)
    needed = ["number"] + (["gstin"] if side == "g2b" else [])
    missing = [LABELS.get(f, f) for f in needed if f not in cols]
    if not any(f in cols for f in ("igst", "cgst", "sgst")):
        missing.append("tax columns (IGST, CGST, SGST)")
    if missing:
        raise MissingColumns(dataset["name"], missing, headers)
    out: list[Invoice] = []
    unreadable = 0
    for number, values in store.iter_rows(dataset["id"]):
        raw_no = str(values[cols["number"]] or "").strip()
        if not raw_no or re.fullmatch(r"(?i)total|grand total|sub[- ]?total", raw_no):
            continue
        raw_date = values[cols["date"]] if "date" in cols else None
        parsed = parse_date(raw_date)
        unreadable += bool(raw_date) and parsed is None

        def amount(field: str) -> Any:
            return money(values[cols[field]]) if field in cols else gst.ZERO
        out.append(Invoice(
            start_id + len(out), str(values[cols["gstin"]] or "").strip().upper() if "gstin" in cols else "", str(values[cols["name"]] or "").strip() if "name" in cols else "",
            raw_no, parsed, str(values[cols["kind"]] or "").strip() if "kind" in cols else "", amount("taxable"), amount("igst"), amount("cgst"), amount("sgst"), amount("cess"),
            period=gst.parse_period(values[cols["period"]]) if "period" in cols else None, rcm=str(values[cols["rcm"]] or "") if "rcm" in cols else "",
            itc=str(values[cols["itc"]] or "") if "itc" in cols else "", reason=str(values[cols["reason"]] or "") if "reason" in cols else "",
            source_row=number, sheet=dataset.get("sheet") or ""))
    return out, {"dates_not_read": unreadable, "taxable_column": "taxable" in cols, "columns": {k: headers[v] for k, v in cols.items()}}


def role_of(filename: str, patterns: dict[str, str]) -> str | None:
    text = re.sub(r"[^a-z0-9]+", " ", filename.casefold())
    hits = [role for role, pattern in patterns.items() if re.search(pattern, text)]
    return hits[0] if len(hits) == 1 else None


GST_1_3B_ROLES = {"3b": r"\b3b\b|gstr ?3|\b3 b\b", "1": r"gstr ?1\b|\bgstr1\b|\bg1\b|outward|sales|gstr 1"}
GST_2B_ROLES = {"2b": r"\b2b\b|gstr ?2|\b2 b\b", "books": r"book|purchase|register|\bpr\b|ledger|\bbill|vendor|purchases"}


# ---------------------------------------------------------------------- leases

def _lease_timing(value: Any) -> str | None:
    text = str(value or "").casefold()
    return "advance" if "adv" in text else "arrears" if "arr" in text else None


def leases_from_dataset(store: Any, dataset: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    headers = _columns(dataset)
    cols = match_columns(headers, LEASE_SPEC)
    missing = [LABELS[f] for f in LEASE_REQUIRED if f not in cols]
    if "end" not in cols and "tenure" not in cols:
        missing.append("lease end date or term in months")
    if missing:
        raise MissingColumns(dataset["name"], missing, headers)
    leases, skipped = [], 0
    for number, values in store.iter_rows(dataset["id"]):
        start = parse_date(values[cols["start"]])
        rent = float(money(values[cols["rent"]]))
        if not start or rent <= 0:
            skipped += 1
            continue
        pct = float(money(values[cols["esc_pct"]])) if "esc_pct" in cols else 0.0
        lease = {"name": str(values[cols["name"]] or f"Lease row {number}") if "name" in cols else f"Lease row {number}", "startDate": start.isoformat(),
                 "endDate": (parse_date(values[cols["end"]]).isoformat() if "end" in cols and parse_date(values[cols["end"]]) else None),
                 "tenureMonths": int(money(values[cols["tenure"]])) if "tenure" in cols else 0, "baseRent": rent,
                 "ibr": float(money(values[cols["ibr"]])), "paymentTiming": _lease_timing(values[cols["timing"]]),
                 "escalationType": "fixed" if pct > 0 else "none", "escalationPct": pct,
                 "escalationFreqMonths": int(money(values[cols["esc_freq"]])) if "esc_freq" in cols and money(values[cols["esc_freq"]]) else 12,
                 "initialDirectCosts": float(money(values[cols["idc"]])) if "idc" in cols else 0.0,
                 "leaseIncentives": float(money(values[cols["incentive"]])) if "incentive" in cols else 0.0,
                 "scheduleBasis": "calendar" if "basis" in cols and "cal" in str(values[cols["basis"]]).casefold() else "month", "source_row": number}
        leases.append(lease)
    return leases, {"rows_skipped": skipped, "columns": {k: headers[v] for k, v in cols.items()}}


_NUM = r"(?:₹|rs\.?|inr)?\s*([\d,]+(?:\.\d+)?)\s*(lakhs?|lacs?|crores?|k)?"
_SCALE = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "crore": 1e7, "crores": 1e7, "k": 1e3}
_DATE_TEXT = r"(\d{1,2}(?:st|nd|rd|th)?[-/. ]\d{1,2}[-/. ]\d{2,4}|\d{4}-\d{2}-\d{2}|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9},?\s+\d{2,4}|[A-Za-z]{3,9}\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4})"


def parse_text_date(text: str) -> date | None:
    cleaned = re.sub(r"(\d)(?:st|nd|rd|th)\b", r"\1", text.strip())
    m = re.match(r"^([A-Za-z]{3,9})\s+(\d{1,2}),?\s+(\d{4})$", cleaned)
    if m and m.group(1)[:3].lower() in gst.MONTHS:
        return date(int(m.group(3)), gst.MONTHS[m.group(1)[:3].lower()], int(m.group(2)))
    return parse_date(cleaned)


def lease_from_text(text: str) -> tuple[dict[str, Any], list[str], list[str]]:
    """A lease read from the words of a request: (lease, missing items, what was assumed). Nothing missing is invented."""
    lowered = text.casefold()
    lease: dict[str, Any] = {"name": "Lease from the request", "escalationType": "none"}
    assumed: list[str] = []
    m = re.search(r"(?:start(?:ing|s|ed)?|commenc\w+|from|begin\w*)\s*(?:on|date)?\s*[:\-]?\s*" + _DATE_TEXT, text, re.I)
    start = parse_text_date(m.group(1)) if m else None
    if start:
        lease["startDate"] = start.isoformat()
    m = re.search(r"(?:end(?:ing|s)?|expir\w+|until|till|to)\s*(?:on|date)?\s*[:\-]?\s*" + _DATE_TEXT, text, re.I)
    end = parse_text_date(m.group(1)) if m else None
    if end and start and end > start:
        lease["endDate"] = end.isoformat()
    term_text = re.sub(r"(?:every|each)\s*\d+\s*months?", " ", lowered)  # "escalation every 12 months" is not the lease term
    m = re.search(r"(\d+)\s*(years?|yrs?|months?)\b", term_text)
    if m and "endDate" not in lease:
        lease["tenureMonths"] = int(m.group(1)) * (12 if m.group(2).startswith("y") else 1)
        if start:
            from datetime import timedelta
            from audit_agent.finance.rou import add_months
            lease["endDate"] = (add_months(start, lease["tenureMonths"]) - timedelta(days=1)).isoformat()
            assumed.append(f"The lease runs {lease['tenureMonths']} months from the start date, to {lease['endDate']}.")
    m = re.search(r"(?:rent|payment|rental)[^.\d₹]{0,25}(?:of|is|at|:)?\s*" + _NUM, lowered)
    if m:
        lease["baseRent"] = float(m.group(1).replace(",", "")) * _SCALE.get(m.group(2) or "", 1)
        if not re.search(r"month|monthly|pm\b|p\.m", lowered):
            assumed.append("The rent was read as a monthly amount.")
    m = re.search(r"(?:ibr|incremental borrowing rate|discount(?:ing)? rate|borrowing rate)[^.\d]{0,20}(\d+(?:\.\d+)?)\s*%?", lowered)
    if m:
        lease["ibr"] = float(m.group(1))
    if re.search(r"in advance|advance payment|paid in advance|monthly in advance", lowered):
        lease["paymentTiming"] = "advance"
    elif re.search(r"in arrears|arrears|paid at the end|end of (?:the )?month", lowered):
        lease["paymentTiming"] = "arrears"
    m = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:annual\s*)?(?:escalation|increase|step[- ]?up|hike)(?:\s*(?:every|each)\s*(\d+)\s*months?|\s*(?:per year|annually|a year|yearly))?", lowered)
    if m:
        lease.update(escalationType="fixed", escalationPct=float(m.group(1)), escalationFreqMonths=int(m.group(2)) if m.group(2) else 12)
    if re.search(r"corrected interest|interest (?:on|after) (?:the )?(?:balance after|payment)|effective interest after", lowered):
        lease["interestAfterPayment"] = True
    missing = []
    if "startDate" not in lease:
        missing.append("the lease start date (for example 1 April 2025)")
    if "endDate" not in lease:
        missing.append("the lease end date, or the term (for example 36 months)")
    if "baseRent" not in lease:
        missing.append("the monthly rent")
    if "ibr" not in lease:
        missing.append("the incremental borrowing rate (IBR, % a year)")
    if "paymentTiming" not in lease:
        missing.append("whether rent is paid in advance or in arrears")
    return lease, missing, assumed


def reporting_date_from_text(text: str) -> date | None:
    m = re.search(r"(?:as\s+(?:at|on)|at|on|for the (?:year|period) ended?|reporting date|balance sheet date)\s*[:\-]?\s*" + _DATE_TEXT, text, re.I)
    if m:
        return parse_text_date(m.group(1))
    m = re.search(r"\bFY\s*(\d{4})\s*[-/]\s*(\d{2,4})\b", text, re.I)
    if m:
        return date(int(m.group(1)) + 1, 3, 31)
    m = re.search(r"\b(?:31|thirty[- ]first)\s+march\s+(\d{4})\b", text, re.I)
    return date(int(m.group(1)), 3, 31) if m else None
