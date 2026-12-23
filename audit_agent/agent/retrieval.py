"""Deterministic passage retrieval over the existing document extraction contract.

Takes a ``DocumentReadResult`` dictionary (version 1.0) and returns the passages
that bear on each requested item. Nothing here extracts documents or calls a model.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Callable

PASSAGE_CHARS = 900
HEADING_CHARS = 70


@dataclass(frozen=True)
class Passage:
    id: str
    text: str
    page: int | None = None
    section: str | None = None
    paragraph: int | None = None
    sheet: str | None = None
    row: int | None = None

    def location(self) -> dict[str, Any]:
        return {"page": self.page, "sheet": self.sheet, "row": self.row, "cell": None,
                "section": self.section, "paragraph": self.paragraph}

    def rendered(self) -> str:
        where = (f" page {self.page}" if self.page else f" paragraph {self.paragraph}" if self.paragraph
                 else f" row {self.row}" if self.row else "")
        return f"[{self.id}{where}] {self.text}"


@dataclass(frozen=True)
class Item:
    key: str
    label: str
    pattern: str | None  # None: a free question, matched on the request's own words


# Each pattern both finds passages and checks that a quotation addresses the item.
ITEMS: dict[str, Item] = {item.key: item for item in (
    Item("parties", "Parties", r"\bbetween\b|\bpart(?:y|ies)\b|by and between|entered into|made by"),
    Item("effective_date", "Effective date", r"effective date|commenc|takes? effect|with effect from|effective from|\bdated\b"),
    Item("duration", "Duration", r"\bterm\b|duration|period of|\bmonths?\b|\byears?\b|expir|remains? in force|valid until"),
    Item("fee", "Fee or rent", r"\bfees?\b|\bcharges?\b|\brent\b|retainer|consideration|remuneration"),
    Item("payment_terms", "Payment terms", r"payment|payable|\binvoices?\b|\bdue\b|\bpay\b|\bpaid\b|\bbills?\b"),
    Item("confidentiality", "Confidentiality", r"confidential|non-disclosure|secrecy"),
    Item("termination", "Termination", r"terminat|notice"),
    Item("dispute_resolution", "Dispute resolution", r"dispute|arbitrat|jurisdiction|\bcourts?\b|mediat|governing law"),
    Item("invoice_number", "Invoice number", r"invoice\s*(?:no\b|number|#)"),
    Item("invoice_date", "Invoice date", r"invoice date|\bdated?\b"),
    Item("vendor", "Vendor", r"vendor|supplier|seller|from:|billed by"),
    Item("total_amount", "Total amount", r"grand total|invoice total|total amount|amount (?:due|payable)|\btotal\b"),
)}
CONTRACT_ITEMS = ["parties", "effective_date", "duration", "fee", "payment_terms", "confidentiality",
                  "termination", "dispute_resolution"]
INVOICE_ITEMS = ["invoice_number", "invoice_date", "vendor", "total_amount"]
FINDING = Item("finding", "Finding", None)

_OVERVIEW = re.compile(r"summar|overview|important|key\s+(?:clauses|terms|points|details)|\bclauses\b|"
                       r"\binspect\b|\bdescribe\b|what(?:'s| is) in\b|\breview this\b|\bread (?:this|these)\b", re.I)
_STOPWORDS = frozenset("""the and for with from that this are was were what which who whom when where why how does
about have has had please tell show give list identify extract summarise summarize inspect check review describe
read document documents file files each these those their there here into over under all any can could would will
you your its it's is of in on to a an or be as at by me my we our do did not say says""".split())


def document_kind(document_type: str) -> str:
    lowered = (document_type or "").casefold()
    if re.search(r"agreement|contract|lease|deed|mou|engagement_letter", lowered):
        return "contract"
    if "invoice" in lowered:
        return "invoice"
    return "other"


def items_for(requested: list[str], document_type: str, prompt: str) -> list[Item]:
    """Items to report: those named in the request, else sensible defaults for the document."""
    named = [ITEMS[key] for key in requested if key in ITEMS]
    if named:
        return named
    kind = document_kind(document_type)
    if _OVERVIEW.search(prompt or ""):
        if kind == "contract":
            return [ITEMS[key] for key in CONTRACT_ITEMS]
        if kind == "invoice":
            return [ITEMS[key] for key in INVOICE_ITEMS]
    return [FINDING]


def requested_location(prompt: str) -> dict[str, int]:
    """A page, paragraph or row the request points at, such as ``{"page": 3}``."""
    for key, pattern in (("page", r"\bpage\s+(?:no\.?\s*)?(\d{1,5})\b"), ("paragraph", r"\bparagraph\s+(\d{1,5})\b"),
                         ("row", r"\brow\s+(\d{1,7})\b")):
        match = re.search(pattern, prompt or "", re.I)
        if match:
            return {key: int(match.group(1))}
    return {}


def at_location(passages: list[Passage], location: dict[str, int]) -> list[Passage]:
    return [p for p in passages if all(getattr(p, key) == value for key, value in location.items())]


def prompt_terms(prompt: str) -> list[str]:
    return [term for term in re.findall(r"[^\W_]{3,}", (prompt or "").casefold()) if term not in _STOPWORDS]


# A line opening with clause numbering ("3. Fees", "3.3 One-time fee"). "lf" is how OCR commonly reads "If".
_CLAUSE_START = re.compile(r"""\s*(?:\d{1,2}(?:\.\d{1,3})+\.?|\d{1,2}\.)\s+(?:[A-Z"“(]|lf\b)""")
_CROSS_REFERENCE = re.compile(r"\b(?:clause|section|article|paragraph|schedule|annexure)s?\s*$", re.I)


def _with_clause_breaks(text: str) -> str:
    """Insert a blank line before each numbered clause.

    pdftotext keeps the blank lines between clauses; pdfplumber, pypdf and Tesseract do not.
    """
    out: list[str] = []
    previous = ""
    for line in (text or "").splitlines():
        if previous and _CLAUSE_START.match(line) and not _CROSS_REFERENCE.search(previous):
            out.append("")
        out.append(line)
        previous = line if line.strip() else ""
    return "\n".join(out)


def _blocks(text: str) -> list[str]:
    """Paragraph or clause blocks, with headings joined to the text that follows."""
    raw = [" ".join(block.split()) for block in re.split(r"\n\s*\n", _with_clause_breaks(text))]
    blocks: list[str] = []
    heading = ""
    for block in (b for b in raw if b):
        if len(block) <= HEADING_CHARS and not re.search(r"[.;:!?]$", block) and not re.search(r"\d{3,}", block):
            heading = f"{heading} {block}".strip()
            continue
        blocks.append(f"{heading} {block}".strip() if heading else block)
        heading = ""
    if heading:
        blocks.append(heading)
    pieces: list[str] = []
    for block in blocks:
        while len(block) > PASSAGE_CHARS:
            window = block[:PASSAGE_CHARS]
            cut = max(window.rfind(". "), window.rfind("; "))
            cut = cut + 1 if cut > PASSAGE_CHARS // 3 else (window.rfind(" ") if " " in window else PASSAGE_CHARS)
            pieces.append(block[:cut].strip())
            block = block[cut:].strip()
        if block:
            pieces.append(block)
    return pieces


def passages_from(document: dict[str, Any]) -> list[Passage]:
    """Split a document extraction into located passages, in reading order."""
    passages: list[Passage] = []

    def add(text: str, **location: Any) -> None:
        passages.append(Passage(id=f"S{len(passages) + 1}", text=text, **location))

    sections = document.get("sections") or []
    for section in sections:
        where = section.get("source_location") or {}
        if where.get("kind") == "ocr_line":
            continue  # coordinates for one line of a page whose full text is already a section
        for block in _blocks(str(section.get("text") or "")):
            add(block, page=where.get("page"), paragraph=where.get("paragraph"), section=where.get("section"))
    if not sections:
        for block in _blocks(str(document.get("source_text") or "")):
            add(block)
    for table in document.get("tables") or []:
        headers = table.get("headers") or []
        for row in table.get("rows") or []:
            where = row.get("source_location") or {}
            pairs = [f"{header}: {cell.get('raw_value')}" for header, cell in zip(headers, row.get("cells") or [])
                     if cell.get("raw_value") not in (None, "")]
            if pairs:
                add(" | ".join(pairs)[:PASSAGE_CHARS], page=where.get("page"), sheet=where.get("sheet"),
                    row=where.get("row"), section=where.get("section") or table.get("name"))
    return passages


def rank(passages: list[Passage], item: Item, prompt: str) -> list[int]:
    """Indexes of passages that bear on ``item``, best first, rare matches weighted up."""
    lowered = [p.text.casefold() for p in passages]
    frequency: dict[str, int] = {}

    def weight(term: str) -> float:
        if term not in frequency:
            frequency[term] = sum(term in text for text in lowered)
        return math.log(1 + len(passages) / max(1, frequency[term]))

    extra = prompt_terms(prompt)
    scored = []
    for index, text in enumerate(lowered):
        if item.pattern:
            hits = {match.group(0).casefold() for match in re.finditer(item.pattern, text, re.I)}
        else:
            hits = {term for term in extra if term in text}
        if hits:
            scored.append((-sum(weight(term) for term in hits), index))
    return [index for _, index in sorted(scored)]


def select(passages: list[Passage], items: list[Item], prompt: str, budget_tokens: int,
           cost: Callable[[str], int], per_item: int = 3) -> list[Passage]:
    """Choose passages for every item within the budget, best candidates first.

    Each item gets its best passage before any item gets a second one.
    """
    if sum(cost(p.rendered()) for p in passages) <= budget_tokens:
        return list(passages)
    ranked = []
    for item in items:
        order = rank(passages, item, prompt)
        if item.pattern is None:
            # A free question or summary: matching passages, then an even spread of the rest.
            step = max(1, len(passages) // 12)
            order = order[:10] + [i for i in range(0, len(passages), step) if i not in order[:10]]
            per_item = max(per_item, 22)
        ranked.append(order[:per_item])
    chosen: set[int] = set()
    used = 0
    for position in range(max((len(order) for order in ranked), default=0)):
        for order in ranked:
            if position >= len(order) or order[position] in chosen:
                continue
            price = cost(passages[order[position]].rendered())
            if used + price <= budget_tokens:
                chosen.add(order[position])
                used += price
    return [passages[i] for i in sorted(chosen)]


def batches(passages: list[Passage], items: list[Item], prompt: str, budget_tokens: int,
            cost: Callable[[str], int]) -> list[list[Passage]]:
    """Group not-yet-reviewed passages for a sweep, likeliest first."""
    likely: list[int] = []
    for item in items:
        likely += [i for i in rank(passages, item, prompt) if i not in likely]
    order = likely + [i for i in range(len(passages)) if i not in likely]
    out: list[list[Passage]] = []
    current: list[int] = []
    used = 0
    for index in order:
        price = cost(passages[index].rendered())
        if current and used + price > budget_tokens:
            out.append([passages[i] for i in sorted(current)])
            current, used = [], 0
        if price <= budget_tokens:
            current.append(index)
            used += price
    if current:
        out.append([passages[i] for i in sorted(current)])
    return out
