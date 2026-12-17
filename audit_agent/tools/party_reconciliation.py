"""Deterministic vendor-master and purchase-register checks for bank reconciliations.

These checks are deliberately conservative. Names found inside a bank narration
are supporting evidence only; fuzzy links are labelled for review and never
treated as a confirmed accounting match.
"""

from __future__ import annotations

from collections import defaultdict
from difflib import SequenceMatcher
from typing import Any
import re

from audit_agent.tools.cleaner import parse_currency_or_number, parse_date_iso


_ALIASES = {
    "code": ("vendor_code", "supplier_code", "party_code", "vendor_id", "supplier_id", "creditor_code", "code"),
    "name": ("vendor_name", "supplier_name", "party_name", "vendor", "supplier", "party", "creditor_name", "payee", "beneficiary", "counterparty", "ledger_name", "name"),
    "account": ("vendor_bank_account", "supplier_bank_account", "bank_account_number", "bank_account_no", "account_number", "account_no", "bank_account", "beneficiary_account"),
    "ifsc": ("ifsc_code", "ifsc"),
    "bank": ("vendor_bank_name", "supplier_bank_name", "bank_name", "bank"),
    "date": ("invoice_date", "posting_date", "voucher_date", "bill_date", "document_date", "date"),
    "amount": ("invoice_value", "invoice_total", "invoice_amount", "gross_amount", "bill_amount", "total_amount", "total_value", "n_total", "amount", "total"),
    "tds": ("tds_amount", "tds", "tax_deducted_at_source"),
    "ref": ("vendor_invoice", "supplier_invoice", "invoice_number", "invoice_no", "bill_number", "bill_no", "voucher_no", "voucher"),
    "type": ("transaction_type", "entry_type", "document_type", "type", "prefix"),
    "party": ("vendor_customer_name", "party_name", "vendor_name", "supplier_name", "payee", "beneficiary", "counterparty", "party", "vendor", "supplier", "customer_name"),
    "narration": ("narration", "description", "particulars", "particular", "details", "remarks", "memo", "payment_reference"),
}

_DROP_WORDS = {
    "a", "an", "and", "the", "of", "for", "to", "at", "in", "on", "by",
    "private", "pvt", "limited", "ltd", "llp", "inc", "company", "co",
    "corporation", "corp", "enterprises", "enterprise", "industries", "industry",
}


def _norm_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value or "").lower()).strip("_")


def _field(rows: list[dict[str, Any]], role: str) -> str | None:
    if not rows:
        return None
    columns = list(rows[0])
    norm = {_norm_header(c): c for c in columns}
    aliases = _ALIASES[role]
    for alias in aliases:
        if alias in norm:
            return norm[alias]
    # Prefer whole-token matches; do not let "bank account" become a vendor code.
    for alias in aliases:
        for key, column in norm.items():
            if re.search(r"(?:^|_)" + re.escape(alias) + r"(?:_|$)", key):
                return column
    return None


def _code(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).upper()


def _norm_name(value: Any) -> str:
    words = re.findall(r"[a-z0-9]+", str(value or "").lower())
    return "".join(word for word in words if word not in _DROP_WORDS)


def _display(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _date(value: Any) -> str:
    return parse_date_iso(value) or ""


def _signed(row: dict[str, Any], side: str, result: dict[str, Any]) -> float | None:
    selected = (result.get("columns_used") or {}).get(side) or {}
    params = result.get("matching_parameters") or {}
    amount = selected.get("amount")
    if amount and amount in row:
        value = parse_currency_or_number(row.get(amount))
        if value is not None:
            transaction_type = selected.get("transaction_type")
            if not transaction_type:
                transaction_type = next((c for c in row if _norm_header(c) in {
                    "transaction_type", "type_of_transaction", "entry_type", "transaction_type_name",
                }), None)
            kind = str(row.get(transaction_type) or "").lower() if transaction_type else ""
            if any(x in kind for x in ("payment", "withdraw", "debit", "purchase return", "credit note", "reversal")):
                return round(-abs(value), 2)
            if any(x in kind for x in ("receipt", "deposit", "credit", "refund")):
                return round(abs(value), 2)

            indicator = selected.get("indicator")
            if not indicator:
                indicator = next((c for c in row if _norm_header(c) in {
                    "dr_cr", "drcr", "debit_credit", "credit_debit", "dr_or_cr", "indicator",
                }), None)
            mark = str(row.get(indicator) or "").strip().upper()[:1] if indicator else ""
            if mark in {"D", "C"}:
                if side == "left":
                    debit_is_incoming = bool(params.get("left_debit_is_incoming", True))
                    return round(abs(value) if ((mark == "D") == debit_is_incoming) else -abs(value), 2)
                return round(-abs(value) if mark == "D" else abs(value), 2)
            return round(value, 2)

    # multi_pass_reconcile records the inferred positive and negative columns;
    # older stored results may not have them, so fall back to common labels.
    positive, negative = selected.get("positive"), selected.get("negative")
    if side == "left":
        debit = params.get("left_debit_field")
        credit = params.get("left_credit_field")
        indicator = _field([row], "type") if row else None
        if indicator:
            label = _norm_header(indicator)
            if label in {"dr_cr", "drcr", "debit_credit", "credit_debit", "indicator"}:
                mark = str(row.get(indicator) or "").strip().upper()[:1]
                if mark in {"D", "C"}:
                    is_debit_incoming = bool(params.get("left_debit_is_incoming", True))
                    value = parse_currency_or_number(row.get(amount))
                    if value is not None:
                        return round(abs(value) if ((mark == "D") == is_debit_incoming) else -abs(value), 2)
        if debit and debit in row and credit and credit in row:
            d = parse_currency_or_number(row.get(debit)) or 0.0
            c = parse_currency_or_number(row.get(credit)) or 0.0
            return round(d - c if params.get("left_debit_is_incoming", True) else c - d, 2)
    else:
        debit, credit = params.get("right_debit_field"), params.get("right_credit_field")
        if debit and debit in row and credit and credit in row:
            d = parse_currency_or_number(row.get(debit)) or 0.0
            c = parse_currency_or_number(row.get(credit)) or 0.0
            return round(c - d, 2)
    if positive and negative and positive in row and negative in row:
        pos = parse_currency_or_number(row.get(positive)) or 0.0
        neg = parse_currency_or_number(row.get(negative)) or 0.0
        return round(pos - neg, 2)
    if amount and "-" in amount:
        # The separator is only a fallback for previous results. Prefer the
        # explicit field names added to new engine results.
        candidates = [c for c in row if _norm_header(c) in {"credit", "deposit", "received", "paid_in"}]
        debit_candidates = [c for c in row if _norm_header(c) in {"debit", "withdrawal", "paid_out", "paid"}]
        if candidates or debit_candidates:
            pos = parse_currency_or_number(row.get(candidates[0])) if candidates else 0.0
            neg = parse_currency_or_number(row.get(debit_candidates[0])) if debit_candidates else 0.0
            return round((pos or 0.0) - (neg or 0.0), 2)
    return None


def analyze_vendor_purchase_sources(
    *,
    book_rows: list[dict[str, Any]],
    bank_rows: list[dict[str, Any]],
    vendor_master_rows: list[dict[str, Any]] | None,
    purchase_register_rows: list[dict[str, Any]] | None,
    result: dict[str, Any],
) -> dict[str, Any]:
    """Compare parties across bank, books, vendor master, and purchase register."""
    vendor_master_rows = vendor_master_rows or []
    purchase_register_rows = purchase_register_rows or []
    has_master, has_register = bool(vendor_master_rows), bool(purchase_register_rows)

    master_fields = {k: _field(vendor_master_rows, k) for k in ("code", "name", "account", "ifsc", "bank")}
    register_fields = {k: _field(purchase_register_rows, k) for k in ("code", "name", "date", "amount", "tds", "ref", "type")}
    book_fields = {k: _field(book_rows, k) for k in ("code", "party", "narration")}
    bank_fields = {k: _field(bank_rows, k) for k in ("party", "narration")}

    # A supplier comparison cannot safely continue if the required source fields
    # are not recognised. Keep the source available and explain the gap.
    issues: list[dict[str, Any]] = []
    if has_master and not master_fields.get("name"):
        issues.append({"source": "Vendor master", "query": "Vendor name column was not recognised.", "priority": "High"})
    if has_master and not master_fields.get("code"):
        issues.append({"source": "Vendor master", "query": "Vendor code column was not recognised; name-based links may be used and require review.", "priority": "Medium"})
    if has_register and not register_fields.get("name"):
        issues.append({"source": "Purchase register", "query": "Supplier name column was not recognised.", "priority": "High"})
    if has_register and not register_fields.get("amount"):
        issues.append({"source": "Purchase register", "query": "Invoice value column was not recognised; no purchase amount comparison was made.", "priority": "High"})

    master_by_code: dict[str, dict[str, Any]] = {}
    master_names: list[tuple[str, dict[str, Any]]] = []
    master_duplicates: set[str] = set()
    master_source: list[dict[str, Any]] = []
    for idx, row in enumerate(vendor_master_rows, 1):
        code = _code(row.get(master_fields["code"])) if master_fields.get("code") else ""
        name = _display(row.get(master_fields["name"])) if master_fields.get("name") else ""
        account = _display(row.get(master_fields["account"])) if master_fields.get("account") else ""
        ifsc = _display(row.get(master_fields["ifsc"])) if master_fields.get("ifsc") else ""
        bank = _display(row.get(master_fields["bank"])) if master_fields.get("bank") else ""
        if code:
            if code in master_by_code:
                master_duplicates.add(code)
            else:
                master_by_code[code] = row
        if name:
            master_names.append((name, row))
        master_source.append({"source_row": row.get("source_row", row.get("__source_row__", idx)),
                              "vendor_code": code, "vendor_name": name, "bank_account": account,
                              "ifsc": ifsc, "bank_name": bank, "master_check": "Duplicate code" if code in master_duplicates else "Listed"})
    for item in master_source:
        if item["vendor_code"] in master_duplicates:
            item["master_check"] = "Duplicate code"

    master_by_normalized_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    master_by_token: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    master_by_prefix: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for name, row in master_names:
        normalized = _norm_name(name)
        master_by_normalized_name[normalized].append(row)
        for token in set(re.findall(r"[a-z0-9]+", normalized)):
            master_by_token[token].append((name, row))
        if normalized:
            master_by_prefix[normalized[:2]].append((name, row))

    def master_detail(row: dict[str, Any] | None) -> dict[str, Any] | None:
        if not row:
            return None
        code = _code(row.get(master_fields["code"])) if master_fields.get("code") else ""
        return {
            "code": code,
            "name": _display(row.get(master_fields["name"])) if master_fields.get("name") else "",
            "account": _display(row.get(master_fields["account"])) if master_fields.get("account") else "",
            "ifsc": _display(row.get(master_fields["ifsc"])) if master_fields.get("ifsc") else "",
            "bank": _display(row.get(master_fields["bank"])) if master_fields.get("bank") else "",
        }

    def name_link(value: Any, *, in_narration: bool = False) -> tuple[dict[str, Any] | None, str, float | None]:
        raw = _display(value)
        norm = _norm_name(raw)
        if not norm:
            return None, "Missing party name", None
        exact = master_by_normalized_name.get(norm, [])
        if len(exact) == 1:
            return exact[0], "Name agrees", 1.0
        if len(exact) > 1:
            return None, "Ambiguous vendor-master match", 1.0
        scored: list[tuple[float, str, dict[str, Any]]] = []
        if in_narration:
            candidates = master_names
        else:
            tokens = set(re.findall(r"[a-z0-9]+", norm))
            candidate_map = {(name, id(row)): (name, row) for token in tokens for name, row in master_by_token.get(token, [])}
            candidates = list(candidate_map.values())
            if not candidates:
                candidates = master_by_prefix.get(norm[:2], [])
            if not candidates and len(master_names) <= 1000:
                candidates = master_names
        for name, row in candidates:
            mnorm = _norm_name(name)
            if not mnorm:
                continue
            # Narration links require an unambiguous registered name embedded in
            # the text; fuzzy narration comparisons create too many false hits.
            if in_narration:
                if len(mnorm) >= 5 and mnorm in norm:
                    scored.append((0.99, name, row))
                continue
            score = SequenceMatcher(None, norm, mnorm).ratio()
            token_a, token_b = set(re.findall(r"[a-z0-9]+", norm)), set(re.findall(r"[a-z0-9]+", mnorm))
            overlap = len(token_a & token_b) / max(1, len(token_a | token_b))
            score = max(score, overlap)
            if score >= 0.84:
                scored.append((score, name, row))
        if not scored:
            return None, "No vendor-master match", None
        scored.sort(key=lambda x: x[0], reverse=True)
        if len(scored) > 1 and scored[0][0] - scored[1][0] < 0.04:
            return None, "Ambiguous vendor-master match", scored[0][0]
        return scored[0][2], "Likely name match — review", scored[0][0]

    def link_party(code_value: Any, name_value: Any, *, in_narration: bool = False):
        code = _code(code_value)
        if code and code in master_duplicates:
            return None, "Duplicate vendor code in master", None
        if code and code in master_by_code:
            return master_by_code[code], "Vendor code agrees", 1.0
        linked, status, score = name_link(name_value, in_narration=in_narration)
        if linked:
            return linked, status, score
        if code and has_master:
            return None, "Vendor code not in master", score
        return None, status if has_master else "Vendor master not provided", score

    # Scope purchases to the date range represented by the bank statement. Rows
    # outside that range are separately reported and never mixed into totals.
    bank_dates = [_date(r.get((result.get("columns_used") or {}).get("right", {}).get("date")))
                  for r in bank_rows]
    bank_dates = [d for d in bank_dates if d]
    first_date, last_date = min(bank_dates, default=""), max(bank_dates, default="")
    groups: dict[str, dict[str, Any]] = {}

    def bucket(key: str, code: str = "", name: str = "") -> dict[str, Any]:
        if key not in groups:
            groups[key] = {
                "key": key, "vendor_code": code, "bank_party": "", "book_party": "",
                "master_name": "", "register_name": "", "master_account": "", "master_ifsc": "", "master_bank": "",
                "book_payment": 0.0, "book_receipt": 0.0, "bank_payment": 0.0, "bank_receipt": 0.0,
                "purchase_gross": 0.0, "tds": 0.0, "purchase_net": 0.0,
                "book_rows": [], "bank_rows": [], "purchase_rows": [], "queries": [],
                "book_master_status": "Not assessed", "bank_master_status": "Not assessed",
                "account_status": "Not assessed", "purchase_status": "Not assessed", "link_basis": "",
            }
        g = groups[key]
        if code and not g["vendor_code"]:
            g["vendor_code"] = code
        if name and not g["book_party"]:
            g["book_party"] = name
        return g

    def group_key(code: str, name: str, linked: dict[str, Any] | None) -> tuple[str, str]:
        md = master_detail(linked)
        if md and md.get("code"):
            return "MASTER:" + md["code"], "Vendor master code"
        if code:
            return "CODE:" + code, "Source vendor code"
        norm = _norm_name(name)
        return ("NAME:" + norm, "Normalised name") if norm else ("UNASSIGNED", "No usable vendor key")

    def set_master(g: dict[str, Any], row: dict[str, Any] | None, status: str) -> None:
        md = master_detail(row)
        if md:
            g["master_name"] = g["master_name"] or md["name"]
            g["vendor_code"] = g["vendor_code"] or md["code"]
            g["master_account"] = md["account"] or g["master_account"]
            g["master_ifsc"] = md["ifsc"] or g["master_ifsc"]
            g["master_bank"] = md["bank"] or g["master_bank"]
        return None

    def identity_value(row: dict[str, Any], fields: dict[str, str | None], role: str) -> tuple[str, str]:
        code = _code(row.get(fields.get("code"))) if fields.get("code") else ""
        name_field = fields.get("party") if role == "bank" else (fields.get("party") or fields.get("name"))
        name = _display(row.get(name_field)) if name_field else ""
        narration = _display(row.get(fields.get("narration"))) if fields.get("narration") else ""
        return code, name or narration

    # Books: link by code first, then cautiously by party name.
    book_source = []
    for idx, row in enumerate(book_rows, 1):
        amount = _signed(row, "left", result)
        tx_date = _date(row.get((result.get("columns_used") or {}).get("left", {}).get("date")))
        if amount is None or not tx_date:
            continue
        code, name = identity_value(row, book_fields, "book")
        linked, status, score = link_party(code, name)
        key, basis = group_key(code, name, linked)
        g = bucket(key, code, name)
        g["book_master_status"] = status
        g["link_basis"] = g["link_basis"] or basis
        set_master(g, linked, status)
        if name:
            g["book_party"] = g["book_party"] or name
        if amount < 0:
            g["book_payment"] += abs(amount)
        elif amount > 0:
            g["book_receipt"] += amount
        source_row = row.get("source_row", row.get("__source_row__", idx))
        g["book_rows"].append(str(source_row))
        book_source.append({"source_row": source_row, "date": tx_date, "vendor_code": code, "party": name,
                            "signed_amount": amount, "vendor_master_status": status, "match_basis": basis})
        if has_master and status in {"Vendor code not in master", "No vendor-master match", "Ambiguous vendor-master match"}:
            g["queries"].append(f"Bank-book party '{name or code or 'not stated'}' did not link uniquely to the vendor master.")

    # Bank lines use an explicit payee/counterparty column where available. If
    # absent, only an exact registered-name occurrence in narration is accepted.
    bank_source = []
    account_re = re.compile(r"(?<!\d)\d{9,18}(?!\d)")
    ifsc_re = re.compile(r"\b[A-Z]{4}0[A-Z0-9]{6}\b", re.I)
    for idx, row in enumerate(bank_rows, 1):
        amount = _signed(row, "right", result)
        tx_date = _date(row.get((result.get("columns_used") or {}).get("right", {}).get("date")))
        if amount is None or not tx_date:
            continue
        explicit_party = _display(row.get(bank_fields["party"])) if bank_fields.get("party") else ""
        narration = _display(row.get(bank_fields["narration"])) if bank_fields.get("narration") else ""
        query_name = explicit_party or narration
        linked, status, score = link_party("", query_name, in_narration=not bool(explicit_party))
        code = master_detail(linked).get("code", "") if linked else ""
        key, basis = group_key(code, explicit_party, linked)
        if key == "UNASSIGNED" or (not linked and not explicit_party):
            key = "BANK_UNASSIGNED"
            basis = "No reliable payee identity in statement"
        g = bucket(key, code, explicit_party)
        g["bank_master_status"] = status
        g["link_basis"] = g["link_basis"] or basis
        set_master(g, linked, status)
        if explicit_party:
            g["bank_party"] = g["bank_party"] or explicit_party
        elif linked:
            g["bank_party"] = g["bank_party"] or master_detail(linked)["name"]
        if amount < 0:
            g["bank_payment"] += abs(amount)
        elif amount > 0:
            g["bank_receipt"] += amount
        source_row = row.get("source_row", row.get("__source_row__", idx))
        g["bank_rows"].append(str(source_row))
        narr_text = narration or explicit_party
        accounts = [re.sub(r"\D", "", x) for x in account_re.findall(narr_text)]
        ifscs = [x.upper() for x in ifsc_re.findall(narr_text)]
        account_status = "Not assessed"
        if linked and has_master:
            md = master_detail(linked) or {}
            master_account = re.sub(r"\D", "", md.get("account", ""))
            if not master_account:
                account_status = "No bank account in master"
            elif not accounts:
                account_status = "Statement narration has no account number"
            elif any(a == master_account or (len(a) >= 4 and len(master_account) >= 4 and a[-4:] == master_account[-4:]) for a in accounts):
                account_status = "Agrees on full number or last four digits"
            else:
                account_status = "Different account — review"
        if linked and has_master and ifscs and master_detail(linked).get("ifsc"):
            if master_detail(linked)["ifsc"].upper() in ifscs:
                account_status = "Account / IFSC agrees"
            else:
                account_status = "IFSC differs — review"
        if account_status != "Not assessed":
            g["account_status"] = account_status
        bank_source.append({"source_row": source_row, "date": tx_date, "party": explicit_party,
                            "narration": narration, "signed_amount": amount, "vendor_master_status": status,
                            "account_status": account_status, "match_basis": basis})
        if has_master and status in {"No vendor-master match", "Ambiguous vendor-master match"} and amount < 0:
            g["queries"].append(f"Bank payment on statement row {source_row} could not be tied uniquely to a vendor-master record.")
        if "review" in account_status.lower() or account_status.startswith("Different"):
            g["queries"].append(f"Vendor bank-account check: {account_status}.")

    # Purchase register lines are compared in the bank statement period. Invoice
    # value net of TDS is the amount used; credit notes/returns retain their sign.
    purchase_source: list[dict[str, Any]] = []
    out_of_period: list[dict[str, Any]] = []
    for idx, row in enumerate(purchase_register_rows, 1):
        code = _code(row.get(register_fields["code"])) if register_fields.get("code") else ""
        name = _display(row.get(register_fields["name"])) if register_fields.get("name") else ""
        tx_date = _date(row.get(register_fields["date"])) if register_fields.get("date") else ""
        gross = parse_currency_or_number(row.get(register_fields["amount"])) if register_fields.get("amount") else None
        tds = parse_currency_or_number(row.get(register_fields["tds"])) if register_fields.get("tds") else 0.0
        tds = tds or 0.0
        reference = _display(row.get(register_fields["ref"])) if register_fields.get("ref") else ""
        entry_type = _display(row.get(register_fields["type"])) if register_fields.get("type") else ""
        if gross is None or not name:
            issues.append({"source": "Purchase register", "source_row": row.get("source_row", idx),
                           "query": "Purchase row is missing a recognised supplier name or invoice value.", "priority": "Medium"})
            continue
        if any(term in entry_type.lower() for term in ("credit note", "purchase return", "return of purchase")):
            gross = -abs(gross)
        if first_date and last_date and tx_date and not (first_date <= tx_date <= last_date):
            out_of_period.append({"source_row": row.get("source_row", row.get("__source_row__", idx)),
                                  "date": tx_date, "vendor_code": code, "supplier": name,
                                  "reference": reference, "gross": round(gross, 2), "tds": round(tds, 2)})
            continue
        linked, status, score = link_party(code, name)
        key, basis = group_key(code, name, linked)
        g = bucket(key, code, name)
        g["book_master_status"] = g["book_master_status"] if g["book_rows"] else status
        g["link_basis"] = g["link_basis"] or basis
        set_master(g, linked, status)
        if name:
            g["register_name"] = g["register_name"] or name
        net = gross - (abs(tds) if gross >= 0 else -abs(tds))
        g["purchase_gross"] += gross
        g["tds"] += (abs(tds) if gross >= 0 else -abs(tds))
        g["purchase_net"] += net
        source_row = row.get("source_row", row.get("__source_row__", idx))
        g["purchase_rows"].append(str(source_row))
        purchase_source.append({"source_row": source_row, "date": tx_date, "vendor_code": code,
                                "supplier": name, "invoice_reference": reference, "entry_type": entry_type,
                                "gross_value": round(gross, 2), "tds": round(abs(tds) if gross >= 0 else -abs(tds), 2),
                                "net_payable": round(net, 2), "vendor_master_status": status, "match_basis": basis})
        if has_master and status in {"Vendor code not in master", "No vendor-master match", "Ambiguous vendor-master match"}:
            g["queries"].append(f"Purchase-register supplier '{name}' did not link uniquely to the vendor master.")

    # Enrich status, differences and action queries for every cross-source party.
    vendor_rows: list[dict[str, Any]] = []
    purchase_comparison: list[dict[str, Any]] = []
    tolerance = float((result.get("matching_parameters") or {}).get("amount_tolerance", 0.01))
    for g in groups.values():
        for k in ("book_payment", "book_receipt", "bank_payment", "bank_receipt", "purchase_gross", "tds", "purchase_net"):
            g[k] = round(float(g[k]), 2)
        if has_register:
            diff = round(g["bank_payment"] - g["purchase_net"], 2)
            g["payment_purchase_variance"] = diff
            threshold = max(abs(g["purchase_net"]) * 0.10, 10000.0)
            if not g["purchase_rows"] and g["bank_payment"] > tolerance:
                g["purchase_status"] = "Bank payment; no in-period purchase found"
                g["queries"].append(f"Bank payments of {g['bank_payment']:.2f} have no in-period purchase-register value. Confirm advance, opening creditor, non-purchase expense, or missing invoice.")
            elif not g["bank_rows"] and g["purchase_net"] > tolerance:
                g["purchase_status"] = "Purchase-register only; no in-period bank payment found"
                g["queries"].append(f"Net purchases of {g['purchase_net']:.2f} have no in-period bank payment. Agree to the creditor balance and subsequent settlement.")
            elif abs(diff) <= tolerance:
                g["purchase_status"] = "Bank payments agree to net purchases"
            elif abs(diff) <= threshold:
                g["purchase_status"] = "Within review threshold — confirm"
                g["queries"].append(f"Bank payments and net purchases differ by {diff:.2f}, within the stated 10% / Rs 10,000 review threshold. Auditor confirmation is still required.")
            elif diff > 0:
                g["purchase_status"] = "Bank payments exceed net purchases"
                g["queries"].append(f"Bank payments exceed net purchases by {diff:.2f}. Obtain invoices or explain advances, opening balances, and payments outside the register.")
            else:
                g["purchase_status"] = "Net purchases exceed bank payments"
                g["queries"].append(f"Net purchases exceed in-period bank payments by {abs(diff):.2f}. Agree the balance to the supplier ledger and subsequent payments.")
        else:
            g["payment_purchase_variance"] = None
            g["purchase_status"] = "Purchase register not provided"

        if has_master and g["book_rows"] and g["book_master_status"] in {"Not assessed", "No vendor-master match"}:
            g["book_master_status"] = "No vendor-master match"
        if g["vendor_code"] in master_duplicates:
            g["book_master_status"] = "Duplicate vendor code in master"
            g["queries"].append("The vendor code occurs more than once in the supplied vendor master; confirm the correct master record.")

        name = g["master_name"] or g["book_party"] or g["bank_party"] or g["register_name"] or "Unidentified party"
        if g["book_party"] and g["master_name"] and _norm_name(g["book_party"]) != _norm_name(g["master_name"]):
            if g["book_master_status"] == "Vendor code agrees":
                g["book_master_status"] = "Code agrees; book name differs"
                g["queries"].append(f"Bank book shows '{g['book_party']}' while the vendor master shows '{g['master_name']}'. Confirm the party name.")
        if has_register and g["register_name"] and g["master_name"] and _norm_name(g["register_name"]) != _norm_name(g["master_name"]):
            g["queries"].append(f"Purchase register shows '{g['register_name']}' while the vendor master shows '{g['master_name']}'. Confirm the supplier identity.")
        g["party"] = name
        g["bank_rows_text"] = ", ".join(g["bank_rows"])
        g["book_rows_text"] = ", ".join(g["book_rows"])
        g["purchase_rows_text"] = ", ".join(g["purchase_rows"])
        vendor_rows.append(g)
        purchase_comparison.append({
            "vendor_code": g["vendor_code"], "party": name, "bank_payment": g["bank_payment"],
            "book_payment": g["book_payment"], "purchase_gross": g["purchase_gross"], "tds": g["tds"],
            "purchase_net": g["purchase_net"], "variance_bank_less_purchase": g["payment_purchase_variance"],
            "status": g["purchase_status"], "priority": "High" if g["purchase_status"] in {
                "Bank payment; no in-period purchase found", "Bank payments exceed net purchases"} else (
                "Medium" if g["purchase_status"] == "Net purchases exceed bank payments" else "Review" if "review" in g["purchase_status"].lower() else "Low"),
            "bank_rows": g["bank_rows_text"], "book_rows": g["book_rows_text"],
            "purchase_rows": g["purchase_rows_text"], "queries": " ".join(g["queries"]),
        })

    # Stable sort: highest-risk items first, then largest absolute difference.
    priority_order = {"High": 0, "Medium": 1, "Review": 2, "Low": 3}
    purchase_comparison.sort(key=lambda x: (priority_order.get(x["priority"], 4),
                                             -abs(float(x.get("variance_bank_less_purchase") or 0)),
                                             str(x.get("party") or "").lower()))
    vendor_rows.sort(key=lambda x: (priority_order.get(next((p["priority"] for p in purchase_comparison if p["vendor_code"] == x["vendor_code"] and p["party"] == x["party"]), "Low"), 4),
                                   str(x.get("party") or "").lower()))

    queries = list(issues)
    for row in vendor_rows:
        for query in dict.fromkeys(row["queries"]):
            queries.append({"vendor_code": row["vendor_code"], "party": row["party"], "priority": "High" if any(t in query.lower() for t in ("exceed", "no in-period", "duplicate")) else "Medium",
                            "source": "Vendor / bank / register", "query": query,
                            "bank_rows": row["bank_rows_text"], "book_rows": row["book_rows_text"],
                            "purchase_rows": row["purchase_rows_text"]})
    for row in out_of_period:
        queries.append({"vendor_code": row["vendor_code"], "party": row["supplier"], "priority": "Low",
                        "source": "Purchase register", "query": f"Purchase row {row['source_row']} dated {row['date']} is outside the bank statement period {first_date} to {last_date}; excluded from period totals."})
    for code in sorted(master_duplicates):
        queries.append({"vendor_code": code, "priority": "High", "source": "Vendor master", "query": f"Vendor code {code} is duplicated in the master."})

    return {
        "available": {"vendor_master": has_master, "purchase_register": has_register},
        "period": {"from": first_date, "to": last_date},
        "fields": {"vendor_master": master_fields, "purchase_register": register_fields,
                   "bank_book": book_fields, "bank_statement": bank_fields},
        "checks": {
            "vendor_master_rows": len(master_source), "purchase_register_rows": len(purchase_register_rows),
            "bank_party_rows_reviewed": len(bank_source), "book_party_rows_reviewed": len(book_source),
            "vendors_compared": len(vendor_rows), "purchase_rows_outside_period": len(out_of_period),
            "duplicate_vendor_codes": len(master_duplicates), "open_queries": len(queries),
            "bank_payment_total": round(sum(x["bank_payment"] for x in vendor_rows), 2),
            "book_payment_total": round(sum(x["book_payment"] for x in vendor_rows), 2),
            "purchase_net_total": round(sum(x["purchase_net"] for x in vendor_rows), 2),
        },
        "vendor_rows": vendor_rows,
        "purchase_comparison": purchase_comparison,
        "vendor_master_source": master_source,
        "purchase_register_source": purchase_source,
        "book_party_source": book_source,
        "bank_party_source": bank_source,
        "purchase_rows_outside_period": out_of_period,
        "queries": queries,
        "methodology": {
            "purchase_net": "Invoice value less TDS; rows labelled credit note or purchase return are treated as negative, and signed source amounts are otherwise preserved.",
            "period": "Purchase rows are included only when their invoice/posting date falls inside the bank statement transaction period.",
            "threshold": "A 10% or Rs 10,000 threshold is a review indicator only; it does not clear a difference.",
            "fuzzy_names": "Likely and ambiguous name links remain review items. Bank narration names require an exact embedded vendor name.",
        },
    }

