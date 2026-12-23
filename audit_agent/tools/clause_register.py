"""Clause-by-clause register of any agreement, built only from the document's own words.

No model is involved: every row is text taken from the document, so nothing can be invented.
Amounts, rates, dates and periods are picked out of that text by pattern. Judgement columns
(remarks, risk and the like) are left blank for the reviewer.
"""

from __future__ import annotations

import re
from typing import Any

ROW_CHARS = 1200  # a longer clause continues on the next row, so a table row always fits on a page

_NUMBERED = re.compile(r"^\s*((?:(?:ARTICLE|CLAUSE|SECTION)\s+[\dIVXL]{1,6})|\d{1,2}(?:\.\d{1,3})+\.?|\d{1,2}[.)])"
                       r"(?:\s*[:\-–—]\s*|\s+)(\S.*)$", re.I)
_REFERENCE_AT_END = re.compile(r"\b(?:clause|section|article|paragraph|schedule|annexure)s?\s*$", re.I)
_PAGE_FOOTER = re.compile(r"\bpage\s*\d+(?:\s*(?:of|/)\s*\d+)?\s*$", re.I)

_CATEGORIES = [
    ("Parties", r"\bpart(?:y|ies)\b|between"),
    ("Definitions", r"definition|interpretation"),
    ("Conditions precedent", r"condition[s]? precedent"),
    ("Interest and fees", r"interest|\bfees?\b|charges"),
    ("Rent and deposit", r"\brent\b|deposit"),
    ("Repayment and payment", r"repay|prepay|instal|payment|payable"),
    ("Facility and purpose", r"facility|purpose|disburse|loan amount"),
    ("Security and guarantee", r"secur|collateral|hypothecat|mortgage|guarantee|pledge"),
    ("Representations", r"representation|warrant"),
    ("Default and remedies", r"default|remed|penalt"),
    ("Termination", r"terminat"),
    ("Governing law and disputes", r"governing law|dispute|arbitrat|jurisdiction"),
    ("Confidentiality", r"confidential"),
    ("Covenants and obligations", r"covenant|obligation|maintenance|use of|responsib"),
    ("Notices", r"\bnotices?\b"),
    ("Schedule", r"schedule|annexure|appendix"),
    ("Execution", r"^execution\b|signature|witness"),
    ("General", r"general|miscellaneous|entire agreement"),
]

_MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
_AMOUNT = re.compile(r"(?:\b(?:NPR|NRs\.?|INR|Rs\.?|USD|EUR|GBP|AUD)|[$€£₹]|रु\.?)\s?\d(?:[\d,]*\d)?(?:\.\d+)?"
                     r"(?:\s?(?:million|billion|lakh|crore)\b)?", re.I)
_RATE = re.compile(r"\d+(?:\.\d+)?\s?(?:%|per\s?cent\b)(?:\s*(?:per annum|per month|p\.a\.))?", re.I)
_DATE = re.compile(rf"\b\d{{1,2}}(?:st|nd|rd|th)?\s+{_MONTH},?\s+\d{{4}}\b|\b{_MONTH}\s+\d{{1,2}},?\s+\d{{4}}\b|"
                   r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{2,4}\b", re.I)
_PERIOD = re.compile(r"\b(?:\d{1,4}|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|"
                     r"sixty|ninety)(?:\s*\(\d+\))?\s+(?:consecutive\s+)?(?:(?:monthly|quarterly|annual)\s+)?"
                     r"(?:(?:business|working|calendar)\s+)?(?:days?|weeks?|months?|years?|instal?ments?)\b", re.I)


def _lines(document: dict[str, Any]) -> list[tuple[str, int | None, int | None]]:
    """(line, page, paragraph) in reading order, skipping the per-word OCR duplicates."""
    out: list[tuple[str, int | None, int | None]] = []
    for section in document.get("sections") or []:
        where = section.get("source_location") or {}
        if where.get("kind") == "ocr_line":
            continue
        for line in str(section.get("text") or "").splitlines():
            out.append((line, where.get("page"), where.get("paragraph")))
    if not out:
        out = [(line, None, None) for line in str(document.get("source_text") or "").splitlines()]
    return [(" ".join(text.split()), page, paragraph) for text, page, paragraph in out if text.strip()]


def _is_heading(text: str) -> bool:
    letters = [c for c in text if c.isalpha()]
    return bool(letters) and len(text) <= 90 and text.upper() == text and len(letters) >= 4 and not text.endswith((".", ";", ",", ":"))


def clauses(document: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Return ``(clauses, removed_page_footers)``. Every other line of the document is in exactly one clause."""
    # A scanned or native PDF repeats its table rows in the page text; those are shown as schedules instead.
    in_tables = set()
    for table in document.get("tables") or []:
        grid = [table.get("headers") or []] + [[cell.get("raw_value") for cell in row.get("cells") or []] for row in table.get("rows") or []]
        in_tables.update(" ".join(" ".join(str(v) for v in row if v not in (None, "")).split()).casefold() for row in grid)
    lines = [line for line in _lines(document) if line[1] is None or line[0].casefold() not in in_tables]
    pages_of: dict[str, set[int]] = {}
    for text, page, _ in lines:
        if page is not None:
            pages_of.setdefault(text.casefold(), set()).add(page)
    rows: list[dict[str, Any]] = []
    removed: list[str] = []
    heading = ""
    pending: dict[str, Any] | None = None  # a heading that has no text under it yet
    current: dict[str, Any] | None = None
    previous = ""

    def start(number: str, text: str, page: int | None, paragraph: int | None) -> dict[str, Any]:
        row = {"number": number, "heading": heading, "text": text, "page": page, "paragraph": paragraph}
        rows.append(row)
        return row

    def flush_pending() -> None:
        nonlocal pending
        if pending:
            rows.append(pending)
            pending = None

    for text, page, paragraph in lines:
        if (len(text) <= 100 and _PAGE_FOOTER.search(text)) or len(pages_of.get(text.casefold(), ())) >= 3:
            removed.append(text)
            continue
        match = _NUMBERED.match(text)
        if match and _REFERENCE_AT_END.search(previous):
            match = None  # "... in Clause\n10. ..." is a wrapped reference, not a new clause
        previous = text
        if match:
            number, rest = match.group(1).rstrip(".)"), match.group(2)
            title = _is_heading(rest) or (len(rest) <= 60 and not re.search(r"[.;:!?\d]", rest) and "." not in number)
            if title:
                flush_pending()
                heading, current = rest, None
                pending = {"number": number, "heading": rest, "text": "", "page": page, "paragraph": paragraph}
            else:
                if pending and not number.startswith(pending["number"] + "."):
                    flush_pending()
                pending = None
                current = start(number, rest, page, paragraph)
        elif _is_heading(text):
            flush_pending()
            heading, current = text, None
            pending = {"number": "", "heading": text, "text": "", "page": page, "paragraph": paragraph}
        elif current is None:
            number = pending["number"] if pending else ""
            pending = None
            current = start(number, text, page, paragraph)
        else:
            current["text"] = f"{current['text']} {text}"
    flush_pending()

    split: list[dict[str, Any]] = []
    for row in rows:
        text = row["text"]
        while len(text) > ROW_CHARS:
            cut = text.rfind(". ", 0, ROW_CHARS)
            cut = cut + 1 if cut > ROW_CHARS // 3 else (text.rfind(" ", 0, ROW_CHARS) + 1 or ROW_CHARS)
            split.append({**row, "text": text[:cut].strip()})
            text = text[cut:].strip()
            row = {**row, "number": f"{row['number'].removesuffix(' (cont.)')} (cont.)".strip()}
        split.append({**row, "text": text})
    return split, removed


def category(clause: dict[str, Any]) -> str:
    for source in (clause["heading"], clause["text"]):
        for name, pattern in _CATEGORIES:
            if source and re.search(pattern, source, re.I):
                return name
    return "Other"


def _found(pattern: re.Pattern[str], text: str) -> str:
    return "; ".join(dict.fromkeys(match.group(0).strip() for match in pattern.finditer(text)))


def _location(clause: dict[str, Any]) -> str:
    if clause.get("page"):
        return f"page {clause['page']}"
    return f"para {clause['paragraph']}" if clause.get("paragraph") else ""


def _value(key: str, clause: dict[str, Any]) -> str:
    text = clause["text"]
    join = lambda *parts: "; ".join(p for p in parts if p)
    return {
        "number": lambda: clause["number"], "heading": lambda: clause["heading"], "category": lambda: clause.get("category") or category(clause),
        "text": lambda: text, "amounts": lambda: _found(_AMOUNT, text), "rates": lambda: _found(_RATE, text),
        "money": lambda: join(_found(_AMOUNT, text), _found(_RATE, text)), "dates": lambda: _found(_DATE, text),
        "periods": lambda: _found(_PERIOD, text), "timing": lambda: join(_found(_DATE, text), _found(_PERIOD, text)),
        "location": lambda: _location(clause), "blank": lambda: "",
    }[key]()


# Words people use in questions, and what agreements usually call the same thing.
_CONCEPTS = [r"penalt|penal\b|default", r"\blate\b|overdue|delay|failure|\bmiss|default", r"\bpay|\bpaid|repay", r"interest", r"\bfees?\b|charge",
             r"terminat|cancel|\bend\b", r"maturity|duration|tenure|\bterm of\b|expir", r"secur|collateral|hypothecat|mortgage", r"guarant",
             r"prepay|early repay|pre-clos", r"notice|notify", r"disput|arbitrat|court|jurisdiction", r"covenant|obligation|must\b",
             r"insur", r"rent\b", r"deposit", r"renew|extension|extend", r"disburs|drawdown", r"\bsold\b|\bsell|dispos|transfer", r"purpose|use of", r"law\b|govern"]
_PLAIN = {"what", "when", "where", "which", "does", "the", "this", "that", "with", "will", "happens", "there", "agreement", "document",
          "borrower", "lender", "loan", "much", "happens", "misses", "payment", "many", "have", "from", "about", "under", "should", "would", "could", "tell"}


def closest(document: dict[str, Any], question: str, limit: int = 3) -> list[dict[str, Any]]:
    """Clauses that share the question's subjects, best first. Used when no direct answer could be verified."""
    asked = [pattern for pattern in _CONCEPTS if re.search(pattern, question, re.I)]
    words = {w for w in re.findall(r"[a-z]{4,}", question.casefold()) if w not in _PLAIN}
    words = {w for w in words if not any(re.search(pattern, w) for pattern in asked)}
    scored = []
    for position, clause in enumerate(clauses(document)[0]):
        text = f"{clause['heading']} {clause['text']}".casefold()
        score = 2 * sum(bool(re.search(pattern, text)) for pattern in asked) + sum(w in text for w in words)
        if clause["text"] and score >= min(4, max(2, 2 * len(asked))):
            density = sum(len(re.findall(pattern, text)) for pattern in asked)  # breaks ties: the clause that is about it
            scored.append((-score, -density, position, clause))
    return [clause for *_, clause in sorted(scored, key=lambda item: item[:3])[:limit]]


DEFAULT_COLUMNS = [("Clause", "number", 7), ("Heading", "heading", 13), ("Category", "category", 10),
                   ("Clause wording (from the document)", "text", 40), ("Amounts and rates", "money", 11),
                   ("Dates and periods", "timing", 11), ("Source", "location", 7), ("Reviewer remarks", "blank", 9)]

# A requested column name is matched against these, first hit wins; anything else is left for the reviewer.
_COLUMN_NAMES = [
    (r"remark|comment|observ|review|risk|action|status|conclusion|response", "blank", 12),
    (r"^(?:s\.?\s?n\.?|sr\.?\s?no\.?|serial.*|no\.?|number|(?:clause|section)\s*(?:no\.?|number|ref.*)|ref(?:erence)?)$", "number", 7),
    (r"heading|title|topic|subject|section", "heading", 13), (r"categor|type", "category", 11),
    (r"wording|text|description|detail|particular|summary|provision|^clauses?$|^terms?$", "text", 36),
    (r"amount.*rate|rate.*amount", "money", 12), (r"amount|value|money|fee|rupee", "amounts", 12),
    (r"rate|interest|percent", "rates", 10), (r"date.*period|period.*date", "timing", 12),
    (r"date|deadline", "dates", 12), (r"period|duration|tenure|timeline|days", "periods", 12),
    (r"page|source|location", "location", 7),
]
_COLUMNS_REQUEST = re.compile(
    r"\b(?:columns?|headers?|table headings?|fields)\b\s*(?:(?:should\s+be|as|of|like|named|called|are|with)\b)?\s*[:\-=]?\s*"
    r"(.+?)(?=\.(?:\s|$)|\n|\b(?:in|as|into)\s+(?:an?\s+)?(?:excel|word|pdf|pptx?|powerpoint|csv)\b|$)", re.I)


def requested_columns(prompt: str) -> list[tuple[str, str, int]] | None:
    """Columns the user listed, e.g. "with columns Clause No, Amount and Remarks". ``None`` if none were listed."""
    match = _COLUMNS_REQUEST.search(prompt or "")
    if not match:
        return None
    names = [n.strip(" \"'.:") for n in re.split(r",|;|\||\s+and\s+|\s*&\s+", match.group(1))]
    names = [n for n in names if 0 < len(n) <= 40 and len(n.split()) <= 5]
    if not names:
        return None
    columns = []
    for name in names[:12]:
        key, width = next(((k, w) for pattern, k, w in _COLUMN_NAMES if re.search(pattern, name, re.I)), ("blank", 12))
        columns.append((name[:1].upper() + name[1:], key, width))
    return columns


def register(document: dict[str, Any], prompt: str = "", lessons: dict[str, Any] | None = None) -> dict[str, Any]:
    """``{columns, widths, rows, blank_columns, removed, schedules}`` for one agreement."""
    found, removed = clauses(document)
    lessons = lessons or {}
    applied: list[int] = []
    columns = requested_columns(prompt)  # what this message asks for always beats a saved lesson
    if not columns and lessons.get("columns"):
        lesson_id, names = lessons["columns"]
        columns = requested_columns("columns: " + ", ".join(names))
        applied.append(lesson_id)
    columns = columns or DEFAULT_COLUMNS
    for clause in found:
        wording = clause["text"].casefold()
        for lesson_id, mark, name in lessons.get("categories") or []:
            if mark in wording:
                clause["category"] = name
                applied.append(lesson_id)
                break
    schedules = []
    for table in document.get("tables") or []:
        headers = [str(h) for h in table.get("headers") or []]
        rows = [[str(cell.get("raw_value") if cell.get("raw_value") is not None else "") for cell in row.get("cells") or []]
                for row in table.get("rows") or []]
        if headers and rows:
            schedules.append({"columns": headers, "rows": rows})
    return {"columns": [c[0] for c in columns], "widths": [c[2] for c in columns],
            "rows": [[_value(key, clause) for _, key, _ in columns] for clause in found],
            "blank_columns": [name for name, key, _ in columns if key == "blank" and columns is not DEFAULT_COLUMNS],
            "removed": removed, "schedules": schedules, "applied": sorted(set(applied))}
