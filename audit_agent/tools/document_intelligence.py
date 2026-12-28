"""Versioned, source-traceable document extraction contracts and adapters.

This module layers structured extraction over the existing local parsers. It
does not make audit conclusions: field candidates remain candidates until a
person or deterministic procedure validates them against source evidence.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from audit_agent.tools.document_classifier import classify_document

CONTRACT_VERSION = "1.0"
MAX_WORKSHEETS = 100
MAX_ROWS_PER_TABLE = 5000
MAX_CELLS_PER_DOCUMENT = 100000
MAX_DOCUMENT_BYTES = 100 * 1024 * 1024
MAX_PDF_PAGES = 100
MAX_ARCHIVE_UNCOMPRESSED_BYTES = 250 * 1024 * 1024


@dataclass
class SourceLocation:
    kind: str
    page: int | None = None
    sheet: str | None = None
    row: int | None = None
    column: int | None = None
    cell: str | None = None
    table: int | None = None
    paragraph: int | None = None
    section: str | None = None
    coordinates: dict[str, float] | None = None


@dataclass
class ExtractionWarning:
    code: str
    message: str
    location: SourceLocation | None = None
    severity: str = "review"


@dataclass
class ValidationResult:
    code: str
    status: str
    message: str
    location: SourceLocation | None = None


@dataclass
class FieldCandidate:
    field_name: str
    raw_value: Any
    normalized_value: Any
    transformation: str
    confidence: float
    review_required: bool
    review_reason: str | None
    source_location: SourceLocation


@dataclass
class ExtractedCell:
    raw_value: Any
    normalized_value: Any
    source_location: SourceLocation
    number_format: str | None = None
    formula: str | None = None
    cached_value: Any = None
    formula_cache_available: bool | None = None
    field_candidates: list[FieldCandidate] = field(default_factory=list)


@dataclass
class ExtractedRow:
    cells: list[ExtractedCell]
    source_location: SourceLocation
    row_type: str = "data"


@dataclass
class ExtractedTable:
    name: str
    headers: list[str]
    header_rows: list[int]
    rows: list[ExtractedRow]
    source_location: SourceLocation
    confidence: float
    repeated_header_rows: list[int] = field(default_factory=list)
    header_locations: list[SourceLocation] = field(default_factory=list)


@dataclass
class DocumentSection:
    title: str
    text: str
    source_location: SourceLocation
    kind: str = "text"


@dataclass
class DocumentMetadata:
    evidence_id: str | None
    filename: str
    sha256: str | None
    version: int | None
    document_type: str
    document_type_confidence: float
    document_purpose: str
    candidate_financial_content: list[str]
    potential_audit_relevance: str
    missing_information: list[str]
    parser: str
    parser_version: str
    extraction_method: str
    processing_status: str
    extraction_status: str
    contract_version: str = CONTRACT_VERSION


@dataclass
class DocumentReadResult:
    metadata: DocumentMetadata
    sections: list[DocumentSection]
    tables: list[ExtractedTable]
    field_candidates: list[FieldCandidate]
    warnings: list[ExtractionWarning]
    validations: list[ValidationResult]
    source_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Return JSON-safe output; Decimal values are serialized exactly as strings."""
        return _json_safe(asdict(self))


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    return value


FIELD_ALIASES = {
    "transaction_date": ("transaction date", "txn date", "txn dt", "date", "trans date"),
    "posting_date": ("posting date", "post date", "value date", "value dt"),
    "document_date": ("document date", "invoice date", "bill date"),
    "due_date": ("due date", "payment due"),
    "party": ("party", "customer", "vendor", "supplier", "payee", "payer", "name"),
    "account_reference": ("account number", "account no", "reference", "ref no", "utr", "voucher no"),
    "invoice_number": ("invoice number", "invoice no", "bill number", "document number"),
    "description": ("description", "narration", "particulars", "details", "remarks", "memo"),
    "debit": ("debit", "withdrawal", "paid", "dr amount"),
    "credit": ("credit", "deposit", "received", "cr amount"),
    "amount": ("amount", "total", "net amount", "gross amount"),
    "running_balance": ("running balance", "balance", "ledger balance"),
    "opening_balance": ("opening balance", "brought forward"),
    "closing_balance": ("closing balance", "ending balance"),
    "currency": ("currency", "ccy"),
    "tax_gst": ("gst", "cgst", "sgst", "igst", "tax amount", "vat"),
}


def _normalise_header(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold()).strip()


def _field_for_header(value: Any) -> str | None:
    header = _normalise_header(value)
    # Specific aliases precede broad labels like "amount" and "date".
    for field_name, aliases in FIELD_ALIASES.items():
        if any(header == alias or (len(alias) > 4 and alias in header) for alias in aliases):
            return field_name
    return None


def _normalise_amount(value: Any) -> tuple[Decimal | None, str, str | None]:
    if value is None or isinstance(value, bool):
        return None, "not parsed", "Amount is blank or not numeric."
    if isinstance(value, (int, float, Decimal)):
        try:
            amount = Decimal(str(value))
            return (amount, "numeric value converted exactly to Decimal", None) if amount.is_finite() else (None, "rejected non-finite amount", "Amount is not finite.")
        except InvalidOperation:
            return None, "not parsed", "Amount is not a valid number."
    raw = str(value).strip()
    if not raw:
        return None, "not parsed", "Amount is blank."
    negative = raw.startswith("(") and raw.endswith(")")
    cleaned = re.sub(r"(?i)\b(?:INR|USD|EUR|GBP|JPY|AUD|CAD|Rs\.?)\s*", "", raw)
    cleaned = re.sub(r"[₹$€£]", "", cleaned).strip()
    cleaned = cleaned.replace(" ", "").replace("(", "").replace(")", "")
    suffix = re.search(r"(?i)(cr|dr)$", cleaned)
    sign = -1 if negative else 1
    if suffix:
        suffix_sign = -1 if suffix.group(1).casefold() == "dr" else 1
        if negative and suffix_sign > 0:
            return None, "not parsed", "Parentheses conflict with a credit/debit suffix."
        sign = suffix_sign
        cleaned = cleaned[:-2]
    if cleaned.count(".") > 1:
        return None, "not parsed", "Multiple decimal separators make the amount ambiguous."
    transform = "currency symbols removed; source sign and separator convention retained"

    def valid_grouping(groups: list[str]) -> bool:
        if len(groups) < 2 or not all(group.isdigit() for group in groups):
            return False
        if not 1 <= len(groups[0]) <= 3 or len(groups[-1]) != 3:
            return False
        tail_lengths = [len(group) for group in groups[1:]]
        return all(length == 3 for length in tail_lengths) or (
            len(tail_lengths) >= 2 and all(length == 2 for length in tail_lengths[:-1]) and tail_lengths[-1] == 3)

    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            before, after = cleaned.rsplit(",", 1)
            groups = before.split(".")
            if len(after) not in {1, 2} or not valid_grouping(groups):
                return None, "not parsed", "Mixed decimal and grouping separators are ambiguous."
            cleaned = "".join(groups) + "." + after
            transform += "; European grouping dots removed and decimal comma converted"
        else:
            before, after = cleaned.rsplit(".", 1)
            groups = before.split(",")
            if len(after) not in {1, 2} or not valid_grouping(groups):
                return None, "not parsed", "Mixed decimal and grouping separators are ambiguous."
            cleaned = "".join(groups) + "." + after
            transform += "; grouping commas removed"
    elif "," in cleaned:
        groups = cleaned.split(",")
        if valid_grouping(groups):
            cleaned = "".join(groups)
            transform += "; grouping commas removed"
        else:
            return None, "not parsed", "Comma separator could be a decimal or grouping mark; confirm the locale."
    try:
        amount = Decimal(cleaned) * sign
    except InvalidOperation:
        return None, "not parsed", "Amount contains unrecognised characters or separators."
    if not amount.is_finite():
        return None, "rejected non-finite amount", "Amount is not finite."
    return amount, transform + "; debit/credit sign retained", None


def _normalise_date(value: Any) -> tuple[str | None, str, str | None]:
    if isinstance(value, datetime):
        return value.date().isoformat(), "datetime converted to ISO date", None
    if isinstance(value, date):
        return value.isoformat(), "date converted to ISO date", None
    raw = str(value or "").strip()
    if not raw:
        return None, "not parsed", "Date is blank."
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%d-%b-%Y", "%d %b %Y", "%d-%B-%Y", "%d %B %Y"):
        try:
            return datetime.strptime(raw, fmt).date().isoformat(), f"parsed using {fmt}", None
        except ValueError:
            continue
    m = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})[/-](\d{2,4})", raw)
    if m:
        a, b, y = (int(x) for x in m.groups())
        if a <= 12 and b <= 12 and a != b:
            return None, "not normalized", "Date order is ambiguous (day/month versus month/day)."
        day, month = (a, b) if a > 12 else (b, a)
        year = y + (2000 if y < 100 else 0)
        try:
            return date(year, month, day).isoformat(), "unambiguous numeric date normalized to ISO", None
        except ValueError:
            return None, "not parsed", "Date is outside the calendar."
    return None, "not parsed", "Date format is not recognized without guessing."


def _candidate(field_name: str, raw: Any, location: SourceLocation) -> FieldCandidate:
    if field_name in {"debit", "credit", "amount", "running_balance", "opening_balance", "closing_balance", "tax_gst"}:
        normalized, transform, reason = _normalise_amount(raw)
    elif field_name in {"transaction_date", "posting_date", "document_date", "due_date"}:
        normalized, transform, reason = _normalise_date(raw)
    elif raw is None or str(raw).strip() == "":
        normalized, transform, reason = None, "not normalized", "Source value is blank."
    else:
        normalized, transform, reason = str(raw).strip(), "surrounding whitespace removed", None
    return FieldCandidate(field_name, raw, normalized, transform,
                          0.95 if normalized is not None else 0.2,
                          reason is not None, reason, location)


def _classify(text: str, headers: list[str]) -> tuple[str, float, str, list[str], str, list[str]]:
    base = classify_document(text or "")
    joined = (text + " " + " ".join(headers)).casefold()
    dtype = str(base.get("document_type") or "unknown")
    confidence = float(base.get("confidence") or 0.0)
    if any(term in joined for term in ("bank book", "cash book", "bank ledger", "bank a/c ledger")):
        dtype, confidence = "bank_book", max(confidence, 0.82)
    elif "bank" in joined and any(term in joined for term in ("withdrawal", "deposit", "ifsc", "statement period", "value date")):
        dtype, confidence = "bank_statement", max(confidence, 0.78)
    has_transaction_signals = any(term in joined for term in ("narration", "transaction date", "withdrawal", "deposit", "voucher no"))
    has_date_field = any(_field_for_header(header) in {"transaction_date", "posting_date"} for header in headers)
    has_amount_field = any(_field_for_header(header) in {"amount", "debit", "credit"} for header in headers)
    has_transactions = has_transaction_signals or (has_date_field and has_amount_field)
    if dtype == "bank_statement":
        purpose, relevance = "Bank statement with transaction evidence", "candidate_transaction_evidence"
    elif dtype == "bank_book":
        purpose, relevance = "Bank or cash ledger postings", "candidate_transaction_evidence"
    elif dtype == "service_agreement":
        purpose, relevance = "Contractual service terms", "supporting_contract_not_transaction_evidence"
    elif dtype == "invoice":
        purpose, relevance = "Billing and tax document", "candidate_billing_evidence"
    elif dtype == "financial_statement":
        purpose, relevance = "Period-level financial reporting", "candidate_financial_statement"
    elif has_transactions:
        purpose, relevance = "Tabular financial records; identity needs review", "potential_transaction_evidence_review"
    else:
        purpose, relevance = "General document content", "undetermined"
    fields = sorted({candidate for header in headers if (candidate := _field_for_header(header))})
    missing = []
    if relevance == "candidate_transaction_evidence":
        if not any(x in fields for x in ("transaction_date", "posting_date")):
            missing.append("transaction or posting date column")
        if not any(x in fields for x in ("amount", "debit", "credit")):
            missing.append("amount, debit or credit column")
    return dtype, confidence, purpose, fields, relevance, missing


def _cell_candidates(raw: Any, header: str, location: SourceLocation) -> list[FieldCandidate]:
    field_name = _field_for_header(header)
    return [_candidate(field_name, raw, location)] if field_name else []


def _text_field_candidates(text: str) -> list[FieldCandidate]:
    """Identify labeled financial values in prose as low-confidence candidates."""
    found: list[FieldCandidate] = []
    money = r"(?:INR|USD|EUR|GBP|Rs\.?|₹|\$|€|£)?\s*[-(]?\d[\d,. ]*(?:\d|\))?(?:\s*(?:CR|DR))?"
    amount_label = re.compile(rf"(?i)\b(amount|consideration|monthly rent|rent|fee|principal|deposit|tax|gst|invoice total|grand total|balance)\b[^\n\d]{{0,24}}({money})")
    date_pattern = r"\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{4}"
    labelled_date = re.compile(rf"(?i)\b(transaction|posting|value|invoice|document|due)\s+date\b\s*[:#-]?\s*({date_pattern})")
    labelled_reference = re.compile(r"(?i)\b(invoice|bill|document|account|reference|ref|utr|voucher)\s*(?:no\.?|number|#)\s*[:#-]?\s*([A-Z0-9][A-Z0-9./_-]{1,40})")
    labelled_party = re.compile(r"(?i)\b(vendor|supplier|customer|party|payee|payer)\s*[:=-]\s*([A-Z0-9][A-Z0-9 &,.'/-]{1,80})")
    for line_no, line in enumerate(text.splitlines(), 1):
        for match in amount_label.finditer(line):
            raw = match.group(2).strip()
            if not re.search(r"\d", raw):
                continue
            normalized, transformation, reason = _normalise_amount(raw)
            location = SourceLocation(kind="text_line", row=line_no, section=match.group(1))
            found.append(FieldCandidate(
                "amount", raw, normalized, transformation, 0.6 if normalized is not None else 0.2,
                True, reason or "Value was extracted from prose using a nearby monetary label; confirm the complete clause and currency.", location,
            ))
        for match in labelled_date.finditer(line):
            label = match.group(1).casefold()
            field_name = {"transaction": "transaction_date", "posting": "posting_date", "value": "posting_date",
                          "invoice": "document_date", "document": "document_date", "due": "due_date"}[label]
            raw = match.group(2)
            normalized, transformation, reason = _normalise_date(raw)
            found.append(FieldCandidate(field_name, raw, normalized, transformation, 0.65 if normalized else 0.35,
                                        True, reason or "Date was extracted from prose; verify its meaning and surrounding clause.",
                                        SourceLocation(kind="text_line", row=line_no, section=match.group(0))))
        for match in labelled_reference.finditer(line):
            label = match.group(1).casefold()
            field_name = "invoice_number" if label in {"invoice", "bill", "document"} else "account_reference"
            found.append(FieldCandidate(field_name, match.group(2), match.group(2),
                "labelled identifier retained verbatim", 0.7, True,
                "Identifier was extracted from prose; confirm its type and source context.",
                SourceLocation(kind="text_line", row=line_no, section=match.group(0))))
        for match in labelled_party.finditer(line):
            raw = match.group(2).strip(" .;,")
            found.append(FieldCandidate("party", raw, raw, "labelled party name retained verbatim",
                0.65, True, "Party name was extracted from prose; verify identity against authoritative records.",
                SourceLocation(kind="text_line", row=line_no, section=match.group(0))))
    return found[:200]


def _normalised_header_row(values: list[Any]) -> list[str]:
    return [str(v).strip() if v is not None and str(v).strip() else f"column_{i + 1}" for i, v in enumerate(values)]


def _detect_header(rows: list[list[Any]], scan_rows: int = 40) -> tuple[int | None, list[str], list[int], float]:
    best: tuple[int, list[str], list[int], int] | None = None
    aliases = tuple(alias for group in FIELD_ALIASES.values() for alias in group)
    for index, row in enumerate(rows[:scan_rows]):
        filled = [x for x in row if x is not None and str(x).strip()]
        numbers = sum(isinstance(x, (int, float)) and not isinstance(x, bool) for x in filled)
        if filled and numbers * 2 > len(filled):
            continue  # a row that is mostly amounts is data or a total line, not the headings
        labels = _normalised_header_row(row)
        text = " ".join(_normalise_header(x) for x in labels)
        count = sum(1 for alias in aliases if alias in text)
        nonempty = sum(bool(_normalise_header(x)) for x in row)
        # Common multi-row headers: combine two adjacent rows only if this
        # materially increases the number of recognizable field labels.
        combined = labels
        header_rows = [index + 1]
        if index + 1 < min(len(rows), scan_rows):
            lower = rows[index + 1]
            combined = [" ".join(str(x).strip() for x in (a, b) if x is not None and str(x).strip())
                        for a, b in zip(row, lower)]
            combined_text = " ".join(_normalise_header(x) for x in combined)
            combined_count = sum(1 for alias in aliases if alias in combined_text)
            lower_header_hits = sum(_field_for_header(value) is not None for value in lower)
            if lower_header_hits >= 2 and combined_count > count:
                labels, count, header_rows = combined, combined_count, [index + 1, index + 2]
        score = count * 5 + nonempty
        if count and (best is None or score > best[3]):
            best = (index, labels, header_rows, score)
    if not best:
        return None, [], [], 0.0
    idx, labels, header_rows, score = best
    confidence = min(0.98, 0.45 + 0.08 * sum(_field_for_header(x) is not None for x in labels))
    return idx, labels, header_rows, confidence


_HEADING_WORD = re.compile(r"^\W*(?:details?|values?|terms?|descriptions?|particulars|amounts?|remarks?|conditions?|requirements?|limits?|items?|clauses?|s(?:l|r|\.)?\.?\s*no\.?|no\.?|name|date|"
                           r"status|rate|ratio|covenants?|parameters?|heads?)\b[^\d]{0,25}$", re.I)


def _word_table_header(matrix: list[list[Any]]) -> tuple[int | None, list[str], list[int], float]:
    """The heading row of a table in a Word document, which is at its top or missing altogether.

    A list of terms ("Loan amount | Rs 4,50,00,000") has no headings: a row further down that happens to hold a known word
    ("Processing fee") must not be taken for one, because every row above it would be lost.
    """
    if not matrix:
        return None, [], [], 0.0
    index, headers, header_rows, confidence = _detect_header(matrix)

    def filled(row: list[Any]) -> list[str]:
        return [str(v).strip() for v in row if v is not None and str(v).strip()]
    pair = max((len(row) for row in matrix), default=0) == 2
    if pair and index is not None and re.search(r"\d", " ".join(filled(matrix[index])[1:])) and not re.search(r"\b(?:19|20)\d{2}\b", str(matrix[index][-1])):
        index = None  # "Loan amount | Rs 10,00,000" is the first term, not a heading
    if index is not None and all(len(filled(row)) < 2 for row in matrix[:index]) and len(matrix) > max(header_rows):
        return index, headers, header_rows, confidence
    top = next((i for i, row in enumerate(matrix) if len(filled(row)) >= 2), 0)
    first = filled(matrix[top])
    if len(first) > 2 and not any(re.search(r"\d", v) for v in first) or first and all(_HEADING_WORD.match(v) for v in first):
        return top, _normalised_header_row(matrix[top]), [top + 1], 0.6
    if pair:
        return -1, ["Item", "Details"], [], 0.5   # a list of terms: every row is kept
    return None, [], [], 0.0


def _column_letter(column: int) -> str:
    from openpyxl.utils import get_column_letter
    return get_column_letter(column)


def _excel(path: Path, evidence_id: str | None, sha256: str | None, version: int | None):
    import openpyxl
    import zipfile

    with zipfile.ZipFile(str(path), "r") as archive:
        if sum(member.file_size for member in archive.infolist()) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError("Workbook uncompressed contents exceed the extraction limit.")

    formula_wb = openpyxl.load_workbook(str(path), data_only=False, read_only=True, keep_vba=path.suffix.lower() == ".xlsm")
    cached_wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True, keep_vba=path.suffix.lower() == ".xlsm")
    warnings: list[ExtractionWarning] = []
    validations: list[ValidationResult] = []
    tables: list[ExtractedTable] = []
    worksheet_text: list[str] = []
    cell_count = 0
    usable = 0
    if len(formula_wb.worksheets) > MAX_WORKSHEETS:
        warnings.append(ExtractionWarning("worksheet_limit_reached", f"Only the first {MAX_WORKSHEETS} worksheets were inspected."))
    for ws in formula_wb.worksheets[:MAX_WORKSHEETS]:
        remaining = max(1, MAX_CELLS_PER_DOCUMENT - cell_count)
        sheet_max_columns = int(ws.max_column or 300)
        sheet_max_rows = int(ws.max_row or (MAX_ROWS_PER_TABLE + 40))
        max_columns = max(1, min(sheet_max_columns, 300, remaining))
        max_rows = max(40, min(MAX_ROWS_PER_TABLE + 40, remaining // max_columns + 40))
        bounded_rows = min(sheet_max_rows, max_rows)
        source_rows = list(ws.iter_rows(min_row=1, max_row=bounded_rows,
                                        min_col=1, max_col=max_columns))
        cached_rows = list(cached_wb[ws.title].iter_rows(
            min_row=1, max_row=bounded_rows, min_col=1, max_col=max_columns))
        sheet_loc = SourceLocation(kind="sheet", sheet=ws.title)
        rows = [[cell.value for cell in row] for row in source_rows]
        if not any(any(v not in (None, "") for v in row) for row in rows):
            continue
        usable += 1
        if sheet_max_rows > max_rows or sheet_max_columns > max_columns:
            warnings.append(ExtractionWarning("worksheet_truncated", f"Worksheet {ws.title} exceeded the configured row or column window; only the leading bounded range was read.", sheet_loc))
        # A formula is never a heading: headings are read from what the cells show (their cached results).
        shown_rows = [[(cached.value if isinstance(raw, str) and raw.startswith("=") else raw)
                       for raw, cached in zip(row_values, [c for c in cached_row])]
                      for row_values, cached_row in zip(rows, cached_rows)]
        header_idx, headers, header_rows, confidence = _detect_header(shown_rows)
        if header_idx is not None:
            preamble_rows = rows[:header_idx]
            summary_rows = [row for row in rows[max(header_rows):]
                            if any(term in " ".join(str(value or "") for value in row).casefold()
                                   for term in ("opening balance", "closing balance", "statement period", "reporting period"))]
        else:
            preamble_rows = rows[:20]
            summary_rows = []
        useful_text = [" | ".join(str(value) for value in row if value not in (None, ""))
                       for row in preamble_rows + summary_rows if any(value not in (None, "") for value in row)]
        if useful_text:
            worksheet_text.append(f"Worksheet {ws.title}:\n" + "\n".join(useful_text))
        if header_idx is None:
            warnings.append(ExtractionWarning("table_header_not_found", f"No confident table header found in worksheet {ws.title}.", sheet_loc))
            # Retain a bounded raw table rather than silently dropping content.
            headers = [f"column_{i + 1}" for i in range(max((len(r) for r in rows[:20]), default=0))]
            header_idx, header_rows, confidence = -1, [], 0.25
        first_data_index = max(header_rows) if header_rows else 0
        seen_headers: set[str] = set()
        for col, header in enumerate(headers, 1):
            norm = _normalise_header(header)
            if norm in seen_headers:
                warnings.append(ExtractionWarning("duplicate_header", f"Duplicate column header: {header}", SourceLocation(kind="cell", sheet=ws.title, row=header_idx + 1, column=col, cell=f"{_column_letter(col)}{max(header_idx + 1, 1)}")))
            seen_headers.add(norm)
        out_rows: list[ExtractedRow] = []
        repeated: list[int] = []
        for row_no in range(first_data_index, len(rows)):
            if len(out_rows) >= MAX_ROWS_PER_TABLE or cell_count >= MAX_CELLS_PER_DOCUMENT:
                warnings.append(ExtractionWarning("document_limit_reached", "Extraction stopped at the configured row/cell limit.", sheet_loc))
                break
            values = rows[row_no]
            if not any(v not in (None, "") for v in values):
                continue
            row_header_values = [_field_for_header(v) for v in values[:len(headers)]]
            expected_header_values = [_field_for_header(v) for v in headers]
            exact_repeated = [_normalise_header(v) for v in values[:len(headers)]] == [_normalise_header(v) for v in headers]
            mapped_repeated = (any(row_header_values) and row_header_values == expected_header_values)
            if exact_repeated or mapped_repeated:
                repeated.append(row_no + 1)
                continue
            cells: list[ExtractedCell] = []
            for col_idx, header in enumerate(headers, 1):
                cell = source_rows[row_no][col_idx - 1]
                cached_cell = cached_rows[row_no][col_idx - 1]
                raw_value = cell.value
                is_formula = isinstance(raw_value, str) and raw_value.startswith("=")
                cached_value = cached_cell.value if is_formula else None
                cache_available = (cached_value is not None) if is_formula else None
                from openpyxl.utils import get_column_letter
                loc = SourceLocation(kind="cell", sheet=ws.title, row=row_no + 1, column=col_idx,
                                     cell=f"{get_column_letter(col_idx)}{row_no + 1}")
                candidates = _cell_candidates(cached_value if is_formula and cache_available else raw_value, header, loc)
                extracted = ExtractedCell(raw_value=raw_value, normalized_value=(cached_value if is_formula and cache_available else raw_value),
                                          source_location=loc, number_format=getattr(cell, "number_format", None),
                                          formula=raw_value if is_formula else None, cached_value=cached_value,
                                          formula_cache_available=cache_available, field_candidates=candidates)
                if is_formula and not cache_available:
                    warnings.append(ExtractionWarning("formula_cache_unavailable", "Formula present but the workbook has no cached result; GenesisAI did not calculate it.", loc))
                    validations.append(ValidationResult("formula_value_unavailable", "review_required", "Formula result is unavailable; no calculated value is asserted.", loc))
                for candidate in candidates:
                    if candidate.review_required:
                        warnings.append(ExtractionWarning("field_normalization_review", candidate.review_reason or "Normalized value needs review.", loc))
                cells.append(extracted)
                cell_count += 1
            out_rows.append(ExtractedRow(cells, SourceLocation(kind="row", sheet=ws.title, row=row_no + 1)))
        from openpyxl.utils import get_column_letter
        header_locations = [SourceLocation(kind="header_cell", sheet=ws.title, row=header_row,
                                           column=column, cell=f"{get_column_letter(column)}{header_row}")
                            for header_row in header_rows for column in range(1, len(headers) + 1)
                            if header_row - 1 < len(source_rows) and column - 1 < len(source_rows[header_row - 1])]
        tables.append(ExtractedTable(ws.title, headers, header_rows, out_rows, sheet_loc, confidence,
                                     repeated, header_locations))
        if out_rows and any(len(row.cells) != len(headers) for row in out_rows):
            validations.append(ValidationResult("row_column_consistency", "review_required", f"Worksheet {ws.title} contains rows with inconsistent column counts.", sheet_loc))
    formula_wb.close()
    cached_wb.close()
    if not usable:
        warnings.append(ExtractionWarning("no_usable_worksheets", "Workbook contains no non-empty worksheets.", severity="error"))
    return tables, warnings, validations, "openpyxl", "xlsx_formula_and_cached_values", usable > 0, "\n\n".join(worksheet_text)


def _delimited(path: Path, delimiter: str | None = None):
    warnings: list[ExtractionWarning] = []
    validations: list[ValidationResult] = []
    text = path.read_text(encoding="utf-8-sig")
    sample = text[:8192]
    if delimiter:
        sep = delimiter
    else:
        try:
            sep = csv.Sniffer().sniff(sample, delimiters=",\t;|").delimiter
        except csv.Error:
            sep = "\t" if path.suffix.lower() == ".tsv" else ","
            warnings.append(ExtractionWarning("delimiter_ambiguous", f"Delimiter could not be identified confidently; used {sep!r}.", SourceLocation(kind="file")))
    reader = csv.reader(text.splitlines(), delimiter=sep)
    raw_rows = list(reader)
    header_idx, headers, header_rows, confidence = _detect_header(raw_rows)
    if header_idx is None:
        header_idx = 0
        headers = _normalised_header_row(raw_rows[0]) if raw_rows else []
        confidence = 0.35
        warnings.append(ExtractionWarning("header_ambiguous", "No recognizable financial headers; first row was retained as a tentative header.", SourceLocation(kind="row", row=1)))
        validations.append(ValidationResult("header_detection", "review_required", "Column headers are uncertain."))
    out_rows = []
    repeated = []
    for index, row in enumerate(raw_rows[header_idx + len(header_rows) - 1 + 1:], start=header_idx + len(header_rows) + 1):
        if not row or not any(str(v).strip() for v in row):
            continue
        if [_normalise_header(x) for x in row] == [_normalise_header(x) for x in headers]:
            repeated.append(index)
            continue
        if len(row) != len(headers):
            warnings.append(ExtractionWarning("row_width_mismatch", f"Row has {len(row)} values for {len(headers)} columns.", SourceLocation(kind="row", row=index)))
            validations.append(ValidationResult("row_column_consistency", "review_required", "One or more rows do not match the header width.", SourceLocation(kind="row", row=index)))
        cells = []
        for col_idx, header in enumerate(headers, 1):
            raw = row[col_idx - 1] if col_idx <= len(row) else None
            loc = SourceLocation(kind="cell", row=index, column=col_idx)
            candidates = _cell_candidates(raw, header, loc)
            cells.append(ExtractedCell(raw, raw, loc, field_candidates=candidates))
        out_rows.append(ExtractedRow(cells, SourceLocation(kind="row", row=index)))
        if len(out_rows) >= MAX_ROWS_PER_TABLE:
            warnings.append(ExtractionWarning("document_limit_reached", "Extraction stopped at the configured row limit.", SourceLocation(kind="file")))
            break
    header_locations = [SourceLocation(kind="header_cell", row=header_idx + offset + 1, column=col)
                        for offset in range(max(1, len(header_rows))) for col in range(1, len(headers) + 1)]
    table = ExtractedTable("table_1", headers, [header_idx + 1 + x for x in range(len(header_rows))], out_rows,
                           SourceLocation(kind="file"), confidence, repeated, header_locations)
    return [table], warnings, validations, f"csv({sep!r})", "delimited_text", True


def _json_tables(path: Path):
    warnings: list[ExtractionWarning] = []
    validations: list[ValidationResult] = []
    raw = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".jsonl":
        values = [json.loads(line) for line in raw.splitlines() if line.strip()]
    else:
        values = json.loads(raw)
        if isinstance(values, dict):
            arrays = [(k, v) for k, v in values.items() if isinstance(v, list) and v and all(isinstance(x, dict) for x in v)]
            if arrays:
                key, values = arrays[0]
                if len(arrays) > 1:
                    warnings.append(ExtractionWarning("multiple_json_arrays", "Multiple record arrays found; only the first is represented as the primary table.", SourceLocation(kind="file")))
            else:
                values = [values]
        if not isinstance(values, list):
            values = [values]
    records = [item if isinstance(item, dict) else {"value": item} for item in values]
    headers = list(dict.fromkeys(key for item in records for key in item.keys()))
    out_rows = []
    for row_no, record in enumerate(records[:MAX_ROWS_PER_TABLE], 1):
        cells = []
        for col_no, header in enumerate(headers, 1):
            raw_value = record.get(header)
            loc = SourceLocation(kind="json_value", row=row_no, column=col_no, section=str(header))
            cells.append(ExtractedCell(raw_value, raw_value, loc, field_candidates=_cell_candidates(raw_value, header, loc)))
        out_rows.append(ExtractedRow(cells, SourceLocation(kind="json_record", row=row_no)))
    if len(records) > MAX_ROWS_PER_TABLE:
        warnings.append(ExtractionWarning("document_limit_reached", "Extraction stopped at the configured row limit.", SourceLocation(kind="file")))
    header_locations = [SourceLocation(kind="json_key", row=1, column=col, section=str(header))
                        for col, header in enumerate(headers, 1)]
    return [ExtractedTable("records", headers, [1] if headers else [], out_rows,
                           SourceLocation(kind="file"), 0.9, [], header_locations)], warnings, validations, "stdlib-json", "json_records", True


def _docx(path: Path):
    import zipfile
    import xml.etree.ElementTree as ET

    with zipfile.ZipFile(str(path), "r") as archive:
        if sum(member.file_size for member in archive.infolist()) > MAX_ARCHIVE_UNCOMPRESSED_BYTES:
            raise ValueError("DOCX uncompressed contents exceed the extraction limit.")
        xml_bytes = archive.read("word/document.xml")
    root = ET.fromstring(xml_bytes)
    body = next((element for element in root.iter() if element.tag.endswith("}body")), root)
    sections: list[DocumentSection] = []
    tables: list[ExtractedTable] = []
    warnings: list[ExtractionWarning] = []
    candidates: list[FieldCandidate] = []
    sections_titles: list[str] = []
    paragraph_no = 0
    table_matrices: list[list[list[str]]] = []
    table_sections: list[str | None] = []   # the heading each table stands under
    for child in list(body):
        if child.tag.endswith("}p"):
            paragraph_no += 1
            text = "".join(node.text or "" for node in child.iter() if node.tag.endswith("}t")).strip()
            pstyle = next((node.attrib.get("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val", "")
                           for node in child.iter() if node.tag.endswith("}pStyle")), "")
            style = "Heading" if pstyle.lower().startswith("heading") else (pstyle or "Paragraph")
            if not text:
                continue
            if style.lower().startswith("heading"):
                sections_titles.append(text)
            loc = SourceLocation(kind="paragraph", paragraph=paragraph_no, section=" / ".join(sections_titles) or None)
            sections.append(DocumentSection(style, text, loc, "heading" if style.lower().startswith("heading") else "text"))
        elif child.tag.endswith("}tbl"):
            matrix = []
            for row in [node for node in list(child) if node.tag.endswith("}tr")]:
                matrix.append(["".join(text_node.text or "" for text_node in cell.iter() if text_node.tag.endswith("}t")).strip()
                               for cell in list(row) if cell.tag.endswith("}tc")])
            table_matrices.append(matrix)
            table_sections.append(sections_titles[-1] if sections_titles else None)
    for table_no, matrix in enumerate(table_matrices, 1):
        header_idx, headers, header_rows, confidence = _word_table_header(matrix)
        if header_idx is None:
            header_idx, headers, header_rows, confidence = 0, _normalised_header_row(matrix[0] if matrix else []), [1], 0.35
            warnings.append(ExtractionWarning("docx_table_header_ambiguous", f"Table {table_no} headers are uncertain.", SourceLocation(kind="docx_table", table=table_no)))
        rows = []
        for row_no, raw_row in enumerate(matrix[max(header_rows, default=header_idx + 1):], start=max(header_rows, default=header_idx + 1) + 1):
            cells = []
            for col_no, header in enumerate(headers, 1):
                raw = raw_row[col_no - 1] if col_no <= len(raw_row) else None
                loc = SourceLocation(kind="docx_table_cell", table=table_no, row=row_no, column=col_no)
                fc = _cell_candidates(raw, header, loc)
                candidates.extend(fc)
                cells.append(ExtractedCell(raw, raw, loc, field_candidates=fc))
            rows.append(ExtractedRow(cells, SourceLocation(kind="docx_table_row", table=table_no, row=row_no)))
        header_locations = [SourceLocation(kind="docx_table_header", table=table_no, row=header_row,
                                           column=col_no)
                            for header_row in header_rows for col_no in range(1, len(headers) + 1)]
        tables.append(ExtractedTable(f"table_{table_no}", headers, header_rows, rows,
                                     SourceLocation(kind="docx_table", table=table_no, section=table_sections[table_no - 1]),
                                     confidence, [], header_locations))
    full_text = "\n".join([*(section.text for section in sections),
                            *(" ".join(cell for row in matrix for cell in row) for matrix in table_matrices)])
    return sections, tables, warnings, [], full_text, "python-docx", "docx_paragraphs_and_tables", True


def read_document_intelligence(path: str | Path, *, evidence_id: str | None = None,
                               original_filename: str | None = None, file_hash: str | None = None,
                               version: int | None = None, delimiter: str | None = None) -> DocumentReadResult:
    """Read supported documents into a bounded, typed, traceable structure."""
    file_path = Path(path).expanduser().resolve()
    filename = original_filename or file_path.name
    warnings: list[ExtractionWarning] = []
    validations: list[ValidationResult] = []
    sections: list[DocumentSection] = []
    tables: list[ExtractedTable] = []
    full_text = ""
    method = "unknown"
    parser = "stdlib"
    ok = False
    ext = file_path.suffix.casefold()
    if not file_path.is_file():
        warnings.append(ExtractionWarning("file_unavailable", "Document file is unavailable.", severity="error"))
        status = "FAILED"
    elif file_path.stat().st_size > MAX_DOCUMENT_BYTES:
        warnings.append(ExtractionWarning("document_size_limit", f"Document exceeds the {MAX_DOCUMENT_BYTES // (1024 * 1024)} MB extraction limit.", severity="error"))
        status = "FAILED"
    else:
        try:
            if ext in {".xlsx", ".xlsm"}:
                tables, warnings, validations, parser, method, ok, full_text = _excel(file_path, evidence_id, file_hash, version)
                sections = [DocumentSection(table.name, " | ".join(table.headers), table.source_location, "worksheet")
                            for table in tables]
            elif ext in {".xlsb", ".xls"}:
                sheet_rows: list[tuple[str, list[list[Any]]]] = []
                if ext == ".xlsb":
                    try:
                        from pyxlsb import open_workbook
                    except ImportError:
                        warnings.append(ExtractionWarning("optional_parser_unavailable", "pyxlsb is required to read binary Excel workbooks.", severity="error"))
                    else:
                        used_cells = 0
                        with open_workbook(str(file_path)) as workbook:
                            if len(workbook.sheets) > MAX_WORKSHEETS:
                                warnings.append(ExtractionWarning("worksheet_limit_reached", f"Only the first {MAX_WORKSHEETS} worksheets were inspected."))
                            for sheet_name in workbook.sheets[:MAX_WORKSHEETS]:
                                with workbook.get_sheet(sheet_name) as sheet:
                                    matrix = []
                                    for row in sheet.rows():
                                        values = [cell.v for cell in row[:300]]
                                        matrix.append(values)
                                        used_cells += len(values)
                                        if len(matrix) >= MAX_ROWS_PER_TABLE + 40 or used_cells >= MAX_CELLS_PER_DOCUMENT:
                                            warnings.append(ExtractionWarning("document_limit_reached", "Binary workbook extraction reached the configured row/cell limit."))
                                            break
                                    sheet_rows.append((sheet_name, matrix))
                                    if used_cells >= MAX_CELLS_PER_DOCUMENT:
                                        break
                        parser = "pyxlsb"
                        method = "binary_excel_values"
                        warnings.append(ExtractionWarning("formula_metadata_unavailable", "The current XLSB reader returns values only; formula text, cached-value availability and number formats are not exposed."))
                else:
                    from audit_agent.tools.parser import _load_xls_workbook
                    workbook = _load_xls_workbook(str(file_path))
                    if isinstance(workbook, dict):
                        warnings.append(ExtractionWarning("optional_parser_unavailable", workbook.get("error", "xlrd is required to read legacy XLS files."), severity="error"))
                    else:
                        if len(workbook.worksheets) > MAX_WORKSHEETS:
                            warnings.append(ExtractionWarning("worksheet_limit_reached", f"Only the first {MAX_WORKSHEETS} worksheets were inspected."))
                        for sheet in workbook.worksheets[:MAX_WORKSHEETS]:
                            sheet_rows.append((sheet.title, [list(row)[:300] for row in sheet.iter_rows(values_only=True)][:MAX_ROWS_PER_TABLE + 40]))
                        workbook.close()
                        parser = "xlrd"
                        method = "legacy_excel_values"
                        warnings.append(ExtractionWarning("formula_metadata_unavailable", "The current XLS reader returns cell values only; formula text, cached-value availability and number formats are not exposed."))
                for sheet_name, matrix in sheet_rows:
                    idx, headers, header_rows, conf = _detect_header(matrix)
                    if idx is None:
                        warnings.append(ExtractionWarning("table_header_not_found", f"No candidate header found in worksheet {sheet_name}.", SourceLocation(kind="sheet", sheet=sheet_name)))
                        continue
                    rows = []
                    for row_no, values in enumerate(matrix[max(header_rows):], start=max(header_rows) + 1):
                        if not any(x not in (None, "") for x in values):
                            continue
                        cells = []
                        for col_no, header in enumerate(headers, 1):
                            raw = values[col_no - 1] if col_no <= len(values) else None
                            from openpyxl.utils import get_column_letter
                            loc = SourceLocation(kind="cell", sheet=sheet_name, row=row_no, column=col_no,
                                                 cell=f"{get_column_letter(col_no)}{row_no}")
                            cells.append(ExtractedCell(raw, raw, loc, field_candidates=_cell_candidates(raw, header, loc)))
                        rows.append(ExtractedRow(cells, SourceLocation(kind="row", sheet=sheet_name, row=row_no)))
                        if len(rows) >= MAX_ROWS_PER_TABLE:
                            if len(matrix) > row_no:
                                warnings.append(ExtractionWarning("worksheet_truncated", f"Only the first {MAX_ROWS_PER_TABLE} rows of worksheet {sheet_name} were read."))
                            break
                    from openpyxl.utils import get_column_letter
                    header_locations = [SourceLocation(kind="header_cell", sheet=sheet_name, row=header_row,
                                                       column=col_no, cell=f"{get_column_letter(col_no)}{header_row}")
                                        for header_row in header_rows for col_no in range(1, len(headers) + 1)]
                    tables.append(ExtractedTable(sheet_name, headers, header_rows, rows,
                        SourceLocation(kind="sheet", sheet=sheet_name), conf, [], header_locations))
                ok = bool(tables)
            elif ext in {".csv", ".tsv"}:
                tables, warnings, validations, parser, method, ok = _delimited(file_path, delimiter)
            elif ext in {".json", ".jsonl"}:
                tables, warnings, validations, parser, method, ok = _json_tables(file_path)
            elif ext == ".docx":
                sections, tables, warnings, validations, full_text, parser, method, ok = _docx(file_path)
            elif ext == ".pdf" or ext in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}:
                from audit_agent.tools.pdf_reader import read_document
                extracted = read_document(str(file_path), pages=list(range(1, MAX_PDF_PAGES + 1)),
                                          extract_tables=True) if ext == ".pdf" else read_document(str(file_path))
                if ext == ".pdf" and int(extracted.get("total_pages") or 0) > MAX_PDF_PAGES:
                    warnings.append(ExtractionWarning("pdf_page_limit", f"Only the first {MAX_PDF_PAGES} PDF pages were read."))
                silent = [int(p.get("page") or 0) for p in extracted.get("pages") or [] if isinstance(p, dict) and p.get("pictures") and not str(p.get("text") or "").strip()]
                if silent and len(silent) < len(extracted.get("pages") or []):   # scanned pages bound into a document that has text
                    warnings.append(ExtractionWarning("pages_not_read", f"Page {', '.join(map(str, silent[:20]))}{' and more' if len(silent) > 20 else ''} "
                                                      f"{'is a picture' if len(silent) == 1 else 'are pictures'} without readable text."))
                if extracted.get("error"):
                    warnings.append(ExtractionWarning("document_reader_error", str(extracted["error"]), severity="error"))
                full_text = str(extracted.get("full_text") or "")
                for page in extracted.get("pages") or []:
                    if not isinstance(page, dict):
                        continue
                    page_no = int(page.get("page") or len(sections) + 1)
                    page_loc = SourceLocation(kind="page", page=page_no)
                    sections.append(DocumentSection(f"Page {page_no}", str(page.get("text") or ""), page_loc, "page"))
                    for line in page.get("ocr_lines") or []:
                        words = line.get("words") or []
                        if not words:
                            continue
                        x0 = min(float(word.get("x0") or 0) for word in words)
                        x1 = max(float(word.get("x1") or 0) for word in words)
                        y0 = min(float(word.get("y0") or line.get("top") or 0) for word in words)
                        y1 = max(float(word.get("y1") or y0) for word in words)
                        line_no = int(line.get("line") or 0)
                        sections.append(DocumentSection(f"OCR line {line_no}", str(line.get("text") or ""),
                            SourceLocation(kind="ocr_line", page=page_no, row=line_no,
                                           coordinates={"x0": x0, "y0": y0, "x1": x1, "y1": y1}), "ocr_line"))
                for table_index, table in enumerate(extracted.get("tables") or [], 1):
                    raw_rows = table.get("rows") or []
                    if not raw_rows:
                        continue
                    page_no = int(table.get("page") or 1)
                    header_idx, headers, header_rows, header_confidence = _detect_header(raw_rows, scan_rows=10)
                    if header_idx is None:
                        header_idx, headers, header_rows, header_confidence = 0, _normalised_header_row(raw_rows[0]), [1], 0.35
                        warnings.append(ExtractionWarning("pdf_table_header_ambiguous", f"Table on page {page_no} has uncertain headers.", SourceLocation(kind="pdf_table", page=page_no, table=table_index)))
                    bbox = table.get("bbox")
                    coords = bbox if isinstance(bbox, dict) else (
                        {"x0": float(bbox[0]), "y0": float(bbox[1]), "x1": float(bbox[2]), "y1": float(bbox[3])}
                        if isinstance(bbox, (list, tuple)) and len(bbox) == 4 else None)
                    table_loc = SourceLocation(kind="pdf_table", page=page_no, table=table_index, coordinates=coords)
                    if not coords:
                        warnings.append(ExtractionWarning("pdf_table_coordinates_unavailable", "PDF table was extracted without bounding-box coordinates.", table_loc))
                    out_rows = []
                    data_start = max(header_rows)
                    for row_idx, raw_row in enumerate(raw_rows[data_start:], data_start + 1):
                        cells = []
                        for col_idx, header in enumerate(headers, 1):
                            raw = raw_row[col_idx - 1] if col_idx <= len(raw_row) else None
                            loc = SourceLocation(kind="pdf_table_cell", page=page_no, table=table_index, row=row_idx, column=col_idx)
                            cells.append(ExtractedCell(raw, raw, loc, field_candidates=_cell_candidates(raw, header, loc)))
                        out_rows.append(ExtractedRow(cells, SourceLocation(kind="pdf_table_row", page=page_no, table=table_index, row=row_idx)))
                    header_locations = [SourceLocation(kind="pdf_table_header", page=page_no, table=table_index,
                                                       row=header_row, column=col_no)
                                        for header_row in header_rows for col_no in range(1, len(headers) + 1)]
                    tables.append(ExtractedTable(f"page_{page_no}_table_{table_index}", headers, header_rows,
                                                 out_rows, table_loc, header_confidence, [], header_locations))
                if ext != ".pdf" and full_text:
                    warnings.append(ExtractionWarning("ocr_text_only", "Image OCR returned text; table structure and column alignment are not considered reliable."))
                if ext == ".pdf" and extracted.get("ocr_recommended") and not extracted.get("ocr_available"):
                    warnings.append(ExtractionWarning("ocr_unavailable", "The PDF appears to need OCR, but no local OCR engine was available; extracted text may be incomplete."))
                if extracted.get("engine") == "tesseract_ocr":
                    warnings.append(ExtractionWarning("ocr_extraction", "Content was obtained by OCR; verify OCR text and financial values against the image."))
                    if tables:
                        warnings.append(ExtractionWarning("ocr_table_alignment_review", "OCR reconstructed table rows may have uncertain column alignment; verify against page coordinates and the source image."))
                for page in extracted.get("pages") or []:
                    if isinstance(page, dict) and page.get("ocr_lines"):
                        confidences = [float(word.get("confidence")) for line in page.get("ocr_lines", []) for word in line.get("words", [])
                                       if word.get("confidence") is not None and float(word.get("confidence", -1)) >= 0]
                        if confidences and sum(confidences) / len(confidences) < 80:
                            warnings.append(ExtractionWarning("low_ocr_confidence", f"Average OCR word confidence is {sum(confidences) / len(confidences):.1f}%.", SourceLocation(kind="page", page=int(page.get("page") or 1))))
                method = str(extracted.get("engine") or ("native_pdf_text" if ext == ".pdf" else "image_ocr"))
                parser = "pdf_reader" if ext == ".pdf" else "image_reader"
                ok = bool(full_text.strip())
                if full_text.strip() and not tables:
                    warnings.append(ExtractionWarning("table_structure_not_found", "Readable text was extracted, but no reliable table structure was identified."))
            elif ext == ".txt":
                full_text = file_path.read_text(encoding="utf-8-sig")
                if len(full_text) > 200000:
                    warnings.append(ExtractionWarning("text_limit_reached", "Only the first 200,000 characters of the text were read."))
                sections = [DocumentSection("Document text", full_text[:200000], SourceLocation(kind="text_file"), "text")]
                parser, method, ok = "stdlib", "plain_text", bool(full_text.strip())
            else:
                warnings.append(ExtractionWarning("unsupported_format", f"Input format {ext or '(none)'} is unsupported.", severity="error"))
                status = "UNSUPPORTED"
        except Exception as exc:
            detail = str(exc).replace(str(file_path), "[document]")[:240]
            warnings.append(ExtractionWarning("extraction_failed", f"Extraction failed: {type(exc).__name__}: {detail}", severity="error"))
            status = "FAILED"
    if 'status' not in locals():
        status = "EXTRACTED" if ok else "FAILED"
        if ok:
            partial_codes = {"row_width_mismatch", "worksheet_truncated", "worksheet_limit_reached", "document_limit_reached",
                             "pdf_page_limit", "pages_not_read", "text_limit_reached", "table_structure_not_found", "ocr_text_only", "ocr_unavailable"}
            if any(w.code in partial_codes for w in warnings):
                status = "PARTIAL"
            elif any(w.severity == "review" for w in warnings) or any(v.status == "review_required" for v in validations):
                status = "REVIEW_REQUIRED"
    all_headers = [header for table in tables for header in table.headers]
    dtype, type_conf, purpose, financial_fields, relevance, missing = _classify(
        f"{filename}\n{full_text}", all_headers)
    all_candidates = [candidate for table in tables for row in table.rows for cell in row.cells for candidate in cell.field_candidates]
    all_candidates.extend(_text_field_candidates(full_text))
    if any(candidate.field_name in {"amount", "debit", "credit", "tax_gst"} for candidate in all_candidates):
        financial_fields = sorted(set(financial_fields) | {candidate.field_name for candidate in all_candidates
                                                           if candidate.field_name in {"amount", "debit", "credit", "tax_gst"}})
    for table in tables:
        normalized_headers = [_normalise_header(header) for header in table.headers]
        duplicates = sorted({header for header in normalized_headers if header and normalized_headers.count(header) > 1})
        if duplicates:
            warnings.append(ExtractionWarning("duplicate_header", f"Table {table.name} has duplicate headers: {', '.join(duplicates[:8])}.", table.source_location))
            validations.append(ValidationResult("duplicate_headers", "review_required", "Duplicate headers may make field mapping ambiguous.", table.source_location))
        if not table.headers or any(header.startswith("column_") or header.startswith("blank_") for header in table.headers):
            validations.append(ValidationResult("missing_or_ambiguous_headers", "review_required", f"Table {table.name} has missing or ambiguous headers.", table.source_location))
    for table in tables:
        field_columns: dict[str, int] = {}
        for idx, header in enumerate(table.headers):
            field_name = _field_for_header(header)
            if field_name and field_name not in field_columns:
                field_columns[field_name] = idx
        debit_idx, credit_idx = field_columns.get("debit"), field_columns.get("credit")
        balance_idx = field_columns.get("running_balance")

        def row_value(row: ExtractedRow, idx: int | None) -> Decimal | None:
            if idx is None or idx >= len(row.cells):
                return None
            candidate_values = row.cells[idx].field_candidates
            if not candidate_values:
                return None
            value = candidate_values[0].normalized_value
            try:
                return Decimal(str(value)) if value is not None else None
            except InvalidOperation:
                return None

        if debit_idx is not None and credit_idx is not None:
            conflicting = [row for row in table.rows
                           if (row_value(row, debit_idx) or Decimal(0)) != 0
                           and (row_value(row, credit_idx) or Decimal(0)) != 0]
            if conflicting:
                validations.append(ValidationResult(
                    "debit_credit_consistency", "review_required",
                    f"{len(conflicting)} row(s) contain both debit and credit values; verify the source column interpretation.",
                    conflicting[0].source_location,
                ))
        opening_idx, closing_idx = field_columns.get("opening_balance"), field_columns.get("closing_balance")
        if opening_idx is not None and closing_idx is not None and debit_idx is not None and credit_idx is not None and table.rows:
            opening_values = [row_value(row, opening_idx) for row in table.rows]
            closing_values = [row_value(row, closing_idx) for row in table.rows]
            opening = next((value for value in opening_values if value is not None), None)
            closing = next((value for value in reversed(closing_values) if value is not None), None)
            debits = [row_value(row, debit_idx) or Decimal(0) for row in table.rows]
            credits = [row_value(row, credit_idx) or Decimal(0) for row in table.rows]
            if opening is not None and closing is not None:
                net = sum(credits, Decimal(0)) - sum(debits, Decimal(0))
                inverse = sum(debits, Decimal(0)) - sum(credits, Decimal(0))
                if closing == opening + net or closing == opening + inverse:
                    validations.append(ValidationResult("opening_closing_balance_arithmetic", "passed",
                        "Opening and closing balances agree with the table debit/credit totals under a consistent sign convention. This is an arithmetic check only.", table.source_location))
                else:
                    validations.append(ValidationResult("opening_closing_balance_arithmetic", "review_required",
                        "Opening and closing balances do not agree with debit/credit totals; inspect period scope, signs and omitted rows.", table.source_location))
        if balance_idx is not None and debit_idx is not None and credit_idx is not None and len(table.rows) > 1:
            comparisons = []
            for previous, current in zip(table.rows, table.rows[1:]):
                prior_balance = row_value(previous, balance_idx)
                current_balance = row_value(current, balance_idx)
                debit = row_value(current, debit_idx) or Decimal(0)
                credit = row_value(current, credit_idx) or Decimal(0)
                if prior_balance is not None and current_balance is not None and (debit != 0 or credit != 0):
                    comparisons.append((prior_balance, current_balance, debit, credit, current.source_location))
            if comparisons:
                credit_minus_debit = all(after == before + credit - debit for before, after, debit, credit, _ in comparisons)
                debit_minus_credit = all(after == before + debit - credit for before, after, debit, credit, _ in comparisons)
                if credit_minus_debit or debit_minus_credit:
                    validations.append(ValidationResult("running_balance_arithmetic", "passed",
                        "Adjacent running balances agree with debit/credit movement under one consistent sign convention. This checks arithmetic only, not transaction validity.", comparisons[-1][4]))
                else:
                    validations.append(ValidationResult("running_balance_arithmetic", "review_required",
                        "Running-balance arithmetic does not consistently agree with debit/credit values; inspect source signs, omitted rows and extraction alignment.", comparisons[0][4]))
    if full_text:
        period_date = r"(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{1,2}[-\s][A-Za-z]{3,9}[-\s]\d{4})"
        period = re.search(rf"(?i)(?:statement|reporting|financial|period)\s*(?:period)?\s*[:\-]?\s*({period_date}).{{0,30}}?(?:to|through|[-–]).{{0,30}}?({period_date})", full_text)
        if period:
            all_candidates.append(FieldCandidate("period_covered", period.group(0), None,
                                                 "source period phrase retained; dates not normalized without independent parsing", 0.55, True,
                                                 "Period boundaries require review.", SourceLocation(kind="text")))
    if status == "EXTRACTED" and any(candidate.review_required for candidate in all_candidates):
        status = "REVIEW_REQUIRED"
    if status == "EXTRACTED" and (type_conf < 0.7 or missing):
        status = "REVIEW_REQUIRED"
    if not file_hash and file_path.is_file():
        digest = hashlib.sha256()
        with file_path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        file_hash = digest.hexdigest()
    processing_status = {"EXTRACTED": "PARSED", "REVIEW_REQUIRED": "PARSED_REVIEW_REQUIRED",
                         "PARTIAL": "PARTIAL", "FAILED": "FAILED", "UNSUPPORTED": "UNSUPPORTED"}.get(status, "UNKNOWN")
    metadata = DocumentMetadata(evidence_id, filename, file_hash, version, dtype, type_conf, purpose,
                                financial_fields, relevance, missing, parser, "1", method, processing_status, status)
    if not validations and ok:
        validations.append(ValidationResult("extraction_completeness", "passed", "A supported extraction path returned content."))
    return DocumentReadResult(metadata, sections, tables, all_candidates, warnings, validations, full_text[:200000])

