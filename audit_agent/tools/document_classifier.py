"""Deterministic document-type classification for GenesisAI.

The bot must look at an uploaded PDF (or any extracted text) and say, with a
calibrated confidence score, what kind of document it is: a rent agreement, a
bank statement, an invoice, a payslip, and so on. That identification is what
lets the rest of the pipeline pick the right procedure without a human saying
"this is a bank statement".

Why deterministic keyword/jargon scoring rather than the model:

* It is **offline and instant** — no Ollama round-trip, which matters when a
  client drops twenty files at once.
* It is **auditable** — every classification can show exactly which terms in
  the document drove it, so an auditor can see why the bot called something a
  loan agreement.
* It **cannot hallucinate** a confidence it does not have. The local model may
  still be layered on top to break a genuine tie (see
  ``describe_for_model``), but the number comes from evidence on the page.

The taxonomy below is the "knowledge" the bot works from. Each document type
carries the jargon that actually appears on that kind of document, including
the phrasing seen on **scanned** documents (stamp/boilerplate language,
regional banking terms, legal recitals) because those are what OCR recovers.
"""

from __future__ import annotations

import re
from typing import Any

# --------------------------------------------------------------------------- #
# Taxonomy
# --------------------------------------------------------------------------- #
# For each type:
#   label     — human name shown in the UI
#   category  — coarse family, used for routing and the evidence register
#   strong    — jargon that, on its own, is a strong signal of this type. A
#               phrase here is worth 3 points. These are terms that rarely
#               appear on any OTHER kind of document.
#   weak      — supporting vocabulary (1 point). Common across a family, so
#               only meaningful in aggregate.
#   anchors   — if present, at least one must appear for the type to be
#               eligible at full strength; absence halves the score. These are
#               the "it is literally titled this" or structural signals.
#
# All matching is case-insensitive and word-boundary aware (see ``_compile``).
DOCUMENT_TYPES: dict[str, dict[str, Any]] = {
    "bank_statement": {
        "label": "Bank statement",
        "category": "financial_record",
        "anchors": ["statement of account", "account statement", "bank statement",
                    "statement period", "transaction details"],
        "strong": [
            "opening balance", "closing balance", "available balance", "running balance",
            "statement period", "ifsc", "ifsc code", "micr", "value date", "post date",
            "withdrawal amt", "deposit amt", "debit amount", "credit amount",
            "neft", "rtgs", "imps", "upi", "ach", "swift", "iban", "sort code", "routing number",
            "cheque no", "chq no", "narration", "customer id", "cif no",
        ],
        "weak": [
            "account number", "account no", "a/c no", "branch", "statement", "balance",
            "withdrawal", "deposit", "debit", "credit", "transaction", "date", "particulars",
            "overdraft", "interest credited", "minimum balance", "ledger balance",
        ],
    },
    "rent_agreement": {
        "label": "Rent / lease agreement",
        "category": "legal_agreement",
        "anchors": ["rent agreement", "lease agreement", "rental agreement", "lease deed",
                    "leave and license", "tenancy agreement", "rent deed"],
        "strong": [
            "lessor", "lessee", "landlord", "tenant", "demised premises", "leased premises",
            "monthly rent", "security deposit", "lock-in period", "lock in period",
            "leave and license", "licence fee", "license fee", "tenancy", "rent free period",
            "escalation clause", "notice period", "vacate the premises", "quiet enjoyment",
        ],
        "weak": [
            "rent", "lease", "premises", "deposit", "term", "renewal", "maintenance",
            "landlord", "property", "possession", "month", "per month", "schedule of property",
        ],
    },
    "loan_agreement": {
        "label": "Loan agreement",
        "category": "legal_agreement",
        "anchors": ["loan agreement", "loan cum hypothecation", "facility agreement",
                    "credit agreement", "sanction letter"],
        "strong": [
            "borrower", "lender", "co-borrower", "guarantor", "principal amount", "loan amount",
            "rate of interest", "interest rate", "emi", "equated monthly installment",
            "repayment schedule", "tenure", "disbursement", "moratorium", "hypothecation",
            "prepayment", "foreclosure", "default", "collateral", "margin money",
        ],
        "weak": [
            "loan", "interest", "repayment", "installment", "instalment", "principal",
            "sanction", "security", "mortgage", "amount", "monthly", "due",
        ],
    },
    "service_agreement": {
        "label": "Service / vendor agreement",
        "category": "legal_agreement",
        "anchors": ["service agreement", "master service agreement", "consultancy agreement",
                    "vendor agreement", "supply agreement", "statement of work"],
        "strong": [
            "service provider", "scope of work", "deliverables", "service level",
            "statement of work", "consideration", "term of this agreement", "indemnification",
            "limitation of liability", "force majeure", "intellectual property", "milestones",
            "the client", "the vendor", "the contractor",
        ],
        "weak": [
            "services", "agreement", "term", "payment terms", "confidentiality", "warranty",
            "obligations", "termination", "governing law", "parties", "effective date",
        ],
    },
    "employment_agreement": {
        "label": "Employment agreement / offer letter",
        "category": "legal_agreement",
        "anchors": ["employment agreement", "appointment letter", "offer letter",
                    "contract of employment", "letter of appointment"],
        "strong": [
            "employee", "employer", "appointment", "designation", "probation period",
            "notice period", "ctc", "cost to company", "annual compensation", "gross salary",
            "date of joining", "working hours", "non-compete", "garden leave", "appraisal",
        ],
        "weak": [
            "salary", "position", "role", "benefits", "leave", "termination", "company",
            "reporting", "compensation", "duties", "confidentiality",
        ],
    },
    "nda": {
        "label": "Non-disclosure agreement",
        "category": "legal_agreement",
        "anchors": ["non-disclosure agreement", "nda", "confidentiality agreement",
                    "mutual non-disclosure"],
        "strong": [
            "disclosing party", "receiving party", "confidential information",
            "non-disclosure", "trade secrets", "proprietary information",
            "permitted purpose", "return or destroy", "residual knowledge",
        ],
        "weak": [
            "confidential", "disclosure", "information", "obligations", "term", "parties",
            "agreement", "breach", "injunctive relief",
        ],
    },
    "sale_purchase_agreement": {
        "label": "Sale / purchase agreement",
        "category": "legal_agreement",
        "anchors": ["sale deed", "agreement to sell", "sale agreement",
                    "purchase agreement", "conveyance deed", "deed of sale"],
        "strong": [
            "vendor", "purchaser", "sale consideration", "conveyance", "title deed",
            "absolute owner", "free from encumbrances", "sale price", "earnest money",
            "possession of the property", "registration of the sale",
        ],
        "weak": [
            "sale", "purchase", "property", "consideration", "buyer", "seller", "schedule",
            "transfer", "stamp duty", "registration",
        ],
    },
    "invoice": {
        "label": "Invoice / tax invoice",
        "category": "financial_record",
        "anchors": ["tax invoice", "invoice", "commercial invoice", "proforma invoice",
                    "bill of supply"],
        "strong": [
            "invoice number", "invoice no", "invoice date", "bill to", "ship to",
            "hsn code", "sac code", "place of supply", "amount in words", "total amount due",
            "po number", "purchase order no", "taxable value", "grand total", "e-invoice",
            "irn", "qr code",
        ],
        "weak": [
            "invoice", "bill", "quantity", "unit price", "rate", "amount", "subtotal",
            "tax", "discount", "total", "description", "due date", "gst", "vat",
        ],
    },
    "purchase_order": {
        "label": "Purchase order",
        "category": "financial_record",
        "anchors": ["purchase order", "po no", "p.o. number"],
        "strong": [
            "purchase order no", "po number", "p.o. number", "delivery date", "ship to",
            "bill to", "vendor code", "buyer", "requisition", "delivery terms",
            "payment terms", "order quantity",
        ],
        "weak": [
            "order", "quantity", "unit price", "vendor", "supplier", "item", "description",
            "rate", "amount", "total", "delivery",
        ],
    },
    "gst_tax_document": {
        "label": "GST / tax document",
        "category": "financial_record",
        "anchors": ["gstr", "gst return", "form 16", "form 26as", "tds certificate",
                    "income tax return", "challan"],
        "strong": [
            "gstin", "cgst", "sgst", "igst", "cess", "hsn summary", "input tax credit",
            "tds", "tcs", "tan", "assessment year", "form 16", "form 26as", "form 16a",
            "pan of the deductee", "challan identification number", "cin", "arn",
        ],
        "weak": [
            "gst", "tax", "pan", "financial year", "deducted", "deposited", "return",
            "taxable", "exempt", "liability", "refund",
        ],
    },
    "financial_statement": {
        "label": "Financial statement",
        "category": "financial_record",
        "anchors": ["balance sheet", "profit and loss", "profit & loss", "income statement",
                    "statement of financial position", "cash flow statement",
                    "statement of profit and loss"],
        "strong": [
            "balance sheet", "profit and loss account", "statement of financial position",
            "non-current assets", "current liabilities", "shareholders funds", "equity and liabilities",
            "retained earnings", "cash flow from operating", "earnings per share",
            "accumulated depreciation", "reserves and surplus", "comprehensive income",
        ],
        "weak": [
            "assets", "liabilities", "equity", "revenue", "expenses", "depreciation",
            "net profit", "gross profit", "capital", "provisions", "notes to accounts",
        ],
    },
    "trial_balance": {
        "label": "Trial balance / general ledger",
        "category": "financial_record",
        "anchors": ["trial balance", "general ledger", "ledger account", "day book"],
        "strong": [
            "trial balance", "general ledger", "ledger account", "opening balance",
            "closing balance", "debit balance", "credit balance", "group summary",
            "voucher type", "ledger name", "under group",
        ],
        "weak": [
            "debit", "credit", "balance", "account", "ledger", "amount", "particulars",
            "total", "opening", "closing",
        ],
    },
    "payslip": {
        "label": "Payslip / salary slip",
        "category": "financial_record",
        "anchors": ["payslip", "pay slip", "salary slip", "pay advice", "earnings statement"],
        "strong": [
            "basic pay", "basic salary", "house rent allowance", "hra", "gross earnings",
            "net pay", "net salary", "take home", "provident fund", "esi", "professional tax",
            "pay period", "employee code", "uan", "lop", "loss of pay",
        ],
        "weak": [
            "salary", "earnings", "deductions", "allowance", "gross", "net", "pay",
            "employee", "designation", "department", "bank account",
        ],
    },
    "receipt": {
        "label": "Payment receipt",
        "category": "financial_record",
        "anchors": ["receipt", "payment receipt", "money receipt", "cash receipt",
                    "received with thanks"],
        "strong": [
            "received with thanks", "received from", "payment received", "receipt no",
            "receipt number", "paid by", "mode of payment", "on account of",
            "being the amount", "rupees only",
        ],
        "weak": [
            "receipt", "received", "amount", "paid", "payment", "date", "cash", "cheque",
            "towards", "signature",
        ],
    },
    "audit_report": {
        "label": "Auditor's report",
        "category": "assurance",
        "anchors": ["independent auditor's report", "auditors report", "auditor's report"],
        "strong": [
            "in our opinion", "true and fair view", "material misstatement",
            "reasonable assurance", "basis for opinion", "key audit matters",
            "going concern", "responsibilities of management", "standards on auditing",
            "we have audited",
        ],
        "weak": [
            "opinion", "audit", "financial statements", "report", "accounting policies",
            "management", "fraud", "error", "assurance", "compliance",
        ],
    },
    "insurance_policy": {
        "label": "Insurance policy",
        "category": "legal_agreement",
        "anchors": ["policy schedule", "insurance policy", "certificate of insurance"],
        "strong": [
            "policy number", "sum assured", "sum insured", "premium amount", "insured",
            "policyholder", "nominee", "beneficiary", "coverage", "exclusions",
            "grace period", "maturity benefit", "proposer", "date of commencement",
        ],
        "weak": [
            "policy", "premium", "insurance", "coverage", "insured", "claim", "benefit",
            "term", "renewal", "proposal",
        ],
    },
    "utility_bill": {
        "label": "Utility bill",
        "category": "financial_record",
        "anchors": ["electricity bill", "utility bill", "energy bill", "water bill",
                    "gas bill", "telephone bill"],
        "strong": [
            "meter reading", "units consumed", "previous reading", "current reading",
            "consumer number", "connection number", "sanctioned load", "billing period",
            "due date", "bill amount", "tariff", "meter number",
        ],
        "weak": [
            "bill", "consumption", "units", "charges", "due", "amount", "consumer",
            "connection", "period", "arrears",
        ],
    },
}

# Phrases shared by many legal agreements. Their presence confirms "this is a
# contract" but does not pick which one, so they boost the whole legal family
# a little and are used to recognise an *unknown* agreement.
_LEGAL_BOILERPLATE = [
    "this agreement", "whereas", "now therefore", "in witness whereof", "hereinafter",
    "the parties", "governing law", "jurisdiction", "arbitration", "stamp paper",
    "executed on", "witnesseth", "of the one part", "of the other part", "covenants",
    "terms and conditions", "duly executed", "both the parties", "referred to as",
]

_STRONG_WEIGHT = 3.0
_WEAK_WEIGHT = 1.0
_ANCHOR_BONUS = 2.0


def _compile(phrases: list[str]) -> list[tuple[str, re.Pattern[str]]]:
    out = []
    for phrase in phrases:
        # Word-boundary match, tolerant of runs of whitespace that OCR inserts
        # between words ("opening   balance"), and of '.'/'-' inside tokens.
        escaped = re.escape(phrase).replace(r"\ ", r"\s+")
        out.append((phrase, re.compile(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", re.IGNORECASE)))
    return out


# Compile once at import.
_COMPILED: dict[str, dict[str, list[tuple[str, re.Pattern[str]]]]] = {}
for _type, _spec in DOCUMENT_TYPES.items():
    _COMPILED[_type] = {
        "anchors": _compile(_spec.get("anchors", [])),
        "strong": _compile(_spec["strong"]),
        "weak": _compile(_spec["weak"]),
    }
_COMPILED_LEGAL = _compile(_LEGAL_BOILERPLATE)


def _score_type(text: str, type_key: str) -> dict[str, Any]:
    comp = _COMPILED[type_key]
    anchor_hits = [p for p, rx in comp["anchors"] if rx.search(text)]
    strong_hits = [p for p, rx in comp["strong"] if rx.search(text)]
    weak_hits = [p for p, rx in comp["weak"] if rx.search(text)]

    score = len(strong_hits) * _STRONG_WEIGHT + len(weak_hits) * _WEAK_WEIGHT
    if anchor_hits:
        score += _ANCHOR_BONUS
    elif DOCUMENT_TYPES[type_key].get("anchors"):
        # The document is titled nothing like this type: it may still be one
        # (a statement with the header cropped), but trust it less.
        score *= 0.5

    return {
        "type": type_key,
        "label": DOCUMENT_TYPES[type_key]["label"],
        "category": DOCUMENT_TYPES[type_key]["category"],
        "score": round(score, 2),
        "anchors": anchor_hits,
        "strong_signals": strong_hits,
        "weak_signals": weak_hits[:12],
    }


def classify_document(text: str, top_n: int = 4) -> dict[str, Any]:
    """Identify the document type of ``text`` with a calibrated confidence.

    Returns the best type, a 0..1 confidence, and the ranked candidates with
    the exact jargon that fired, so the decision is explainable.
    """
    cleaned = (text or "").strip()
    if len(cleaned) < 15:
        return {
            "document_type": "unknown",
            "label": "Unidentified",
            "category": "unknown",
            "confidence": 0.0,
            "reason": "Too little readable text to classify (the document may be an image-only scan).",
            "candidates": [],
            "matched_terms": [],
        }

    scored = sorted(
        (_score_type(cleaned, t) for t in DOCUMENT_TYPES),
        key=lambda r: r["score"], reverse=True,
    )
    legal_hits = [p for p, rx in _COMPILED_LEGAL if rx.search(cleaned)]

    top = scored[0]
    runner = scored[1] if len(scored) > 1 else {"score": 0.0}

    # --- confidence calibration -------------------------------------------
    # Two independent factors, multiplied:
    #   evidence   — is there enough signal in absolute terms? Saturates so a
    #                document bristling with jargon approaches 1.0.
    #   dominance  — does the winner clearly beat the runner-up? A document
    #                that scores equally for two types should not be confident.
    evidence = 1.0 - pow(2.718281828, -top["score"] / 5.0)  # 0 at score 0, ~0.8 at 8, ~0.95 at 15
    total = top["score"] + runner["score"]
    dominance = 1.0 if total == 0 else 0.5 + 0.5 * ((top["score"] - runner["score"]) / total)
    confidence = round(max(0.0, min(1.0, evidence * dominance)), 3)

    best_type = top["type"]
    label = top["label"]
    category = top["category"]

    # If nothing scored but the page is clearly a contract, say so rather than
    # guessing a specific agreement.
    if top["score"] < 3.0:
        if len(legal_hits) >= 3:
            best_type, label, category = "other_agreement", "Unclassified legal agreement", "legal_agreement"
            confidence = round(min(0.6, 0.15 + 0.08 * len(legal_hits)), 3)
        else:
            best_type, label, category = "unknown", "Unidentified", "unknown"
            confidence = round(evidence * dominance, 3)

    matched = top["anchors"] + top["strong_signals"]
    return {
        "document_type": best_type,
        "label": label,
        "category": category,
        "confidence": confidence,
        "legal_boilerplate_hits": legal_hits[:8],
        "matched_terms": matched[:15],
        "candidates": [
            {"type": c["type"], "label": c["label"], "score": c["score"],
             "matched": (c["anchors"] + c["strong_signals"])[:8]}
            for c in scored[:top_n] if c["score"] > 0
        ],
    }


def describe_for_model(text: str) -> str:
    """A compact brief a small local model can use to confirm an ambiguous call.

    The deterministic classifier owns the decision; this is only for the case
    where two types score close together and the engagement wants a tie-break.
    It never invents evidence — it hands the model the candidates and the terms
    that fired.
    """
    result = classify_document(text)
    lines = [f"Deterministic best guess: {result['label']} "
             f"(confidence {result['confidence']:.0%})."]
    if result["candidates"]:
        lines.append("Candidates by evidence:")
        for c in result["candidates"]:
            terms = ", ".join(c["matched"][:5]) or "weak signals only"
            lines.append(f"  - {c['label']}: score {c['score']} [{terms}]")
    return "\n".join(lines)
