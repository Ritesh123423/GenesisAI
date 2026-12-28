"""Decide what the user is asking for, from the request alone.

The action comes from the wording. The type of document never chooses it, and
response preferences added by the interface are removed before routing.
Reading requests win over a selected capability, and no procedure starts
without an affirmative request.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from audit_agent.agent import capabilities

TASK_MODES = ("document_inspection", "reconciliation", "duplicates", "anomalies", "profiling",
              "sampling", "general", "general_no_reconciliation")
CAPABILITY_MODES = {
    "document_extraction": "document_inspection", "reconciliation": "reconciliation",
    "duplicates": "duplicates", "anomalies": "anomalies", "profiling": "profiling", "sampling": "sampling",
}
_CAPABILITY_PREFIXES = (
    ("document data extraction:", "document_extraction"),
    ("bank and book reconciliation:", "reconciliation"),
    ("duplicate payment detection:", "duplicates"),
    ("anomaly and benford review:", "anomalies"),
    ("data quality review:", "profiling"),
    ("audit sampling:", "sampling"),
)
_GLUED_POLITE = re.compile(r"\b(files?|documents?|reports?|docx|pdf|csv|xlsx|excel|word|summary)(please|pls|plz|thanks|thankyou)\b", re.IGNORECASE)
_PREFERENCE_BLOCK = re.compile(r"\n\s*\[response preferences:.*\]\s*\Z", re.IGNORECASE | re.DOTALL)

_POLITE = capabilities.POLITE
_QUESTION_START = re.compile(
    r"^(?:what|who|whom|whose|when|where|which|why|how|does|do|did|is|are|was|were|has|have|had|"
    r"should|shall|may|might|any)\b")
_READ_VERB = re.compile(
    r"^" + _POLITE + r"(?:inspect|check|analy[sz]e|review|summari[sz]e|summary|describe|show|tell|list|extract|"
    r"identify|read|explain|examine|look|walk|find|give|provide|outline|state|confirm|verify|compare|highlight|report on)\b")
_BARE_COMMAND = re.compile(
    r"^" + _POLITE + r"(?:go ahead|proceed|run(?: it| this| that)?|start|do it|continue|yes|go|begin)\W*$")
_DOCUMENT_NOUN = re.compile(
    r"\b(documents?|workbooks?|spreadsheets?|worksheets?|statements?|files?|evidence|pdf|excel|invoices?|"
    r"contracts?|agreements?|leases?|deeds?|columns?|rows?|clauses?|sheets?|ledgers?)\b")

_ASKS_FOR_WORK = re.compile(r"[?]|\b(?:calculate|compute|prepare|create|generate|build|make|work\s+out|give|show|what|how\s+much|find|need|want|run|check|reconcile|compare|match|schedule|workpaper|working|file|excel|word|pdf|summary)\b")
_IMPERATIVE_DO = re.compile(r"^(?:please\s+)?do\s+(?:the|a|an|this|that|these)\b")  # "Do the bank reco", not "Do you ...?"
_NEGATION = r"(?:do\s+not|don['’]?t|does\s+not|never|without|not\s+to|no\s+need\s+to|avoid|skip)"
_NEGATED_RECONCILIATION = re.compile(
    rf"\b{_NEGATION}\b(?:\W+\w+){{0,6}}?\W+reconcil\w*|\bno\s+(?:bank\s+)?reconciliations?\b")

# "list the items that do not match", "which entries don't agree": this describes what to look for; nothing is declined.
_DESCRIBED = re.compile(r"\b(?:that|which|who|what|it|they|these|those|\w+s|entry|item|cheque|amount|balance|total|bank|book)\s+"
                        r"(?:do|does|did|is|are|were|was)\s*(?:\s+not|n['’]?t)\b", re.I)


def declines_reconciliation(text: str) -> bool:
    return bool(_NEGATED_RECONCILIATION.search(_DESCRIBED.sub(" ", text)))


_RECONCILE = (
    # "reconcile ...", at the start of a request or after a connecting word
    re.compile(r"(?:^|\b(?:and|then|also|to)\s+)" + _POLITE + r"(?:reconcile|reconciling)\b"),
    re.compile(r"^" + _POLITE + r"(?:perform|run|do|start|complete|execute|carry\s+out|prepare|create|generate|"
               r"produce|make|need|want|build)\b[^.?!]{0,50}?\b(?:reconciliations?|reco)\b(?!\s+(?:column|field|status|note))"),
    # "I need the Excel workpaper for the bank reconciliation", "give me the bank reco workpaper"
    re.compile(r"^" + _POLITE + r"(?:(?:i\s+)?(?:need|want|would\s+like)|(?:give|send|get)\s+(?:me|us))\b[^.?!]{0,70}?"
               r"\b(?:bank\s+)?(?:reconciliations?|reco)\b(?!\s+(?:column|field|status|note))"),
    re.compile(r"^" + _POLITE + r"match\b[^.?!]{0,80}?\b(?:against|with|to|and)\b[^.?!]{0,40}?"
               r"\b(?:ledger|books?|bank\s+statement|cash\s*book)\b"),
    re.compile(r"^" + _POLITE + r"(?:bank\s+(?:and|vs\.?|versus|/)\s*book\s+)reconciliation\W*$"),
)
_UNSUPPORTED = (
    ("document_export", re.compile(
        r"^" + _POLITE + r"(?:clean|generate|create|produce|prepare|export|make|draft|build|convert)\b[^.?!]{0,70}?"
        r"\b(?:excel|workbook|spreadsheet|word\s+(?:document|report|file|memo)|docx|memo|powerpoint|pptx|presentation|slides?|deck|pdf|"
        r"report|workpaper)\b")),
    ("mapping", re.compile(r"^" + _POLITE + r"map\b[^.?!]{0,80}?\b(?:ledger|accounts?|invoices?)\b")),
)

_FILE_REQUESTS = (
    re.compile(r"^" + _POLITE + r"(?:give|send|get|provide|share)\s+(?:me|us)\b[^.?!]{0,50}?\b(?:workbook|workpaper|spreadsheet|csv|xlsx|"
               r"excel\s+(?:file|sheet|workbook|report|copy)|(?:pdf|word|powerpoint)\s+(?:report|file|copy|document))\b"),
    re.compile(r"^" + _POLITE + r"(?:export|download|save|convert|write|put)\b[^.?!]{0,70}?\b(?:as|to|into|in)\s+(?:an?\s+)?"
               r"(?:excel|xlsx|csv|pdf|workbook|spreadsheet|word|docx|powerpoint|pptx)\b"),
)
_FORMAT_NOUNS = (r"(?:ms\s+)?word(?:\s+(?:document|doc|file|memo|summary|report))?|docx|excel(?:\s+(?:sheet|file|workbook|workpaper))?|xlsx|workbook|"
                 r"spreadsheet|powerpoint|pptx?|presentation|slides?|deck|csv|markdown|plain[- ]text|text\s+file|txt|pdf(?:\s+(?:report|copy|file|summary))?")
_FORMAT_PHRASE = r"\b(?:in|as|into|to)\s+(?:an?\s+)?(?:" + _FORMAT_NOUNS + r")\b"
_DELIVERABLE = re.compile(
    r"\b(?:export|download|save|generate|create|produce|prepare|build|attach|make|draft|write|compile|"
    r"(?:put|turn|convert)\s+(?:it|this|them|that)\s+(?:in|into|as|to))\b"
    r"[^.?!]{0,70}?\b(excel|xlsx|workbook|spreadsheet|workpaper|csv|pdf|word\s+(?:document|report|file|memo|summary|version)|docx|memo|"
    r"powerpoint|pptx?|presentation|slides?|deck|markdown|plain[- ]text|text\s+file|txt)\b|"
    r"\b(?:give|send|provide|show)\s+(?:me|us)\b[^.?!]{0,60}?\b(excel|xlsx|workbook|spreadsheet|workpaper|csv|powerpoint|pptx?|presentation|slides|"
    r"word\s+(?:document|doc|report|file|memo|summary|version)|docx|pdf\s+(?:report|copy|file|summary|version)|markdown|plain[- ]text|text\s+file|txt)\b|"
    r"\b(?:put|summari[sz]e|list|present|write|show|give|set\s+out|lay\s+out|prepare|produce|findings|summary)\b[^.?!]{0,90}?" + _FORMAT_PHRASE
    # Everyday wording: "break this into a ppt", "i want pdf of this agreement".
    + r"|\b(?:make|break|split|extract|tabulate|arrange|organi[sz]e)\b[^.?!]{0,90}?" + _FORMAT_PHRASE
    + r"|\b(?:give|send|want|need|get)\s+(?:me\s+|us\s+)?(?:an?\s+)?(?:ppt|pptx|pdf|excel|docx|word\s+file|word\s+(?:of|for)\s+(?:this|the|that|it))\b")
_OUTPUT_KINDS = (("pptx", r"\bpptx?\b|powerpoint|presentation|\bslides?\b|\bdeck\b"),
                 ("docx", r"\bdocx\b|\bword\s+(?:document|report|file|doc|memo|summary|version)\b|\bmemo\b|\bword\s+(?:of|for)\s+(?:this|the|that|it)\b|\b(?:in|as|to|into)\s+(?:an?\s+)?(?:ms\s+)?word\b"),
                 ("csv", r"\bcsv\b"), ("md", r"\bmarkdown\b|\bmd\s+file\b|\.md\b"),
                 ("txt", r"plain[- ]text|\btext\s+file\b|\btxt\b|\.txt\b"), ("pdf", r"\bpdf\b"),
                 ("xlsx", r"excel|xlsx|workbook|spreadsheet|workpaper"))
_STYLE_WORDS = (("prose", r"paragraphs?|narrative|prose|written|in\s+words|memo|essay|plain\s+english|readable"),
                ("table", r"tabular|\btables?\b|matrix|schedule|grid|columns?|rows?|register|checklist|clause\s+list"),
                ("brief", r"\bshort\b|\bbrief\b|concise|one[- ]page|headline|executive|high[- ]level|overview"))
_CONTENT_WORDS = (("matrix", r"matrix|clause\s+(?:list|table|schedule)|term\s*sheet|register"),
                  ("findings", r"findings?|exceptions?|issues|red\s+flags|observations"),
                  ("summary", r"summar(?:y|ies|ise|ize)|overview|narrative|key\s+terms"),
                  ("results", r"results?|reconciliation|analysis|totals?"),
                  ("workpaper", r"workpaper"))
DEFAULT_STYLE = {"docx": "prose", "pdf": "prose", "md": "prose", "txt": "prose", "xlsx": "table", "csv": "table", "pptx": "brief"}


_SOURCE_REFERENCE = re.compile(
    r"\b(?:from|in|of|within|inside|on|using)\s+(?:this|the|that|these|those|my|our|attached|uploaded|selected)\s+(?:(?!(?:in|into|as|to)\b)\w+\s+){0,2}?"
    r"(?:excel|xlsx|workbook|spreadsheet|pdf|csv|file|files|sheet|document|presentation|deck|word)\b", re.I)


def strip_sources(text: str) -> str:
    """Remove "from this Excel file" style phrases: they name the input, not a file to create."""
    return _SOURCE_REFERENCE.sub(" ", text)


def output_kinds(text: str) -> list[str]:
    """Every file type named in the text, in the order it is named; a bare "report" means a workbook."""
    lowered = text.casefold()
    found = sorted(((min(m.start() for m in re.finditer(pattern, lowered)), kind)
                    for kind, pattern in _OUTPUT_KINDS if re.search(pattern, lowered)))
    kinds = [kind for _, kind in found]
    return kinds or (["xlsx"] if re.search(r"\breport\b|\bsummary\b", lowered) else [])


def output_kind(text: str) -> str | None:
    found = output_kinds(text)
    return found[0] if found else None


def deliverables(prompt: str) -> list[dict[str, Any]]:
    """What to produce: one entry per file, ``{format, style, content, inferred}``.

    Content and presentation come from the words around each format name ("the narrative summary in Word and the clause
    matrix in Excel"). A format with no words of its own inherits the previous entry's ("findings as CSV, Markdown or text");
    anything still open takes the usual presentation for that format.
    """
    text, _ = split_prompt(prompt)
    text = strip_sources(text)
    lowered = text.casefold()
    if not _DELIVERABLE.search(lowered):
        return []
    mentions = sorted((min(m.start() for m in re.finditer(pattern, lowered)),
                       max(m.end() for m in re.finditer(pattern, lowered) if True), kind)
                      for kind, pattern in _OUTPUT_KINDS if re.search(pattern, lowered))
    inferred = not mentions
    if inferred:
        mentions = [(0, len(lowered), "xlsx")]
    specs: list[dict[str, Any]] = []
    previous_end = 0
    last: dict[str, Any] = {"style": None, "content": None}
    for number, (start, end, kind) in enumerate(mentions):
        window = lowered[previous_end:end]
        upcoming = mentions[number + 1][0] if number + 1 < len(mentions) else len(lowered)
        after = re.split(r"\s+and\s+|,|;|\.\s", lowered[end:upcoming], maxsplit=1)[0]  # words that follow, up to the next item
        previous_end = end
        style = (next((n for n, pat in _STYLE_WORDS if re.search(pat, window)), None)
                 or next((n for n, pat in _STYLE_WORDS if re.search(pat, after)), None) or last["style"])
        content = (next((n for n, pat in _CONTENT_WORDS if re.search(pat, window)), None)
                   or next((n for n, pat in _CONTENT_WORDS if re.search(pat, after)), None) or last["content"])
        if kind == "pptx" and not style:
            style = "brief"
        specs.append({"format": kind, "style": style or DEFAULT_STYLE[kind], "content": content, "inferred": inferred})
        last = {"style": style, "content": content}
    return specs


def requested_outputs(prompt: str) -> list[str]:
    """The file types the user asked to receive. Several types give several files in one turn."""
    return list(dict.fromkeys(spec["format"] for spec in deliverables(prompt)))


def requested_output(prompt: str) -> str | None:
    found = requested_outputs(prompt)
    return found[0] if found else None


ITEM_REQUESTS = (
    ("parties", r"\bpart(?:y|ies)\b|\bwho\b[^.?!]{0,30}\b(?:between|signed)\b"),
    ("effective_date", r"\beffective\s+date\b|\bcommence(?:ment|s)?\b|\bstart\s+date\b"),
    ("duration", r"\bduration\b|\bterm\b(?!\s+sheet)|\btenure\b|\bhow\s+long\b|\bexpir\w*\b|\bend\s+date\b"),
    ("fee", r"\b(?:fees?|rent|charges|retainer|consideration|remuneration)\b|\bhow\s+much\b"),
    ("payment_terms", r"\bpayment\s+terms?\b|\bterms\s+of\s+payment\b|\bpayable\b|\bwhen\b[^.?!]{0,30}\bpa(?:y|id)\b"),
    ("confidentiality", r"\bconfidential\w*|\bnon[- ]disclosure\b|\bnda\b"),
    ("termination", r"\bterminat\w*|\bnotice\s+period\b"),
    ("dispute_resolution", r"\bdisputes?\b|\barbitrat\w*|\bjurisdiction\b|\bgoverning\s+law\b"),
    ("invoice_number", r"\binvoice\s+(?:number|no\b)"),
    ("invoice_date", r"\binvoice\s+date\b"),
    ("total_amount", r"\b(?:invoice|grand)\s+total\b|\btotal\s+amount\b"),
)


@dataclass
class TaskPlan:
    action: str
    task_mode: str
    reason_code: str
    prompt: str
    items: list[str] = field(default_factory=list)
    capability_requested: str = "auto"
    unsupported: str | None = None
    output: str | None = None
    outputs: list[str] = field(default_factory=list)
    deliverables: list[dict[str, Any]] = field(default_factory=list)

    def public(self, evidence_ids: list[str]) -> dict[str, Any]:
        # The internal task mode is not published: existing stream consumers find
        # the reconciliation result by looking for that word as a value or key.
        return {"action": self.action, "items": list(self.items),
                "evidence_ids": evidence_ids, "reason_code": self.reason_code}

    def capability(self) -> dict[str, Any]:
        wanted = CAPABILITY_MODES.get(self.capability_requested)
        overridden = bool(wanted and wanted != self.task_mode)
        reason = None
        if overridden:
            reason = ("The message asks to read the document, so the selected procedure was not run."
                      if self.task_mode == "document_inspection" else
                      "The message asks for something else, so the selected capability was not used.")
        return {"requested": self.capability_requested, "applied": self.action,
                "overridden": overridden, "reason": reason}


def split_prompt(prompt: str) -> tuple[str, str | None]:
    """Remove interface additions; return the user's words and any capability prefix."""
    text = _PREFERENCE_BLOCK.sub("", prompt or "").strip()
    from audit_agent.agent import chat_inputs  # pasted rows are data, never a request: a party name in a row must not steer the routing
    text = chat_inputs.remove_tables(text)
    text = _GLUED_POLITE.sub(r"\1 \2", text)  # "word fileplease" is "word file please"
    lowered = text.casefold()
    for prefix, mode in _CAPABILITY_PREFIXES:
        if lowered.startswith(prefix):
            return text[len(prefix):].strip(), mode
    return text, None


def requested_items(text: str) -> list[str]:
    lowered = text.casefold()
    return [key for key, pattern in ITEM_REQUESTS if re.search(pattern, lowered)]


def _clauses(text: str) -> list[str]:
    # Commas separate clauses, so "without reconciling anything, list ..." keeps its request.
    parts = re.split(r"[.!?;,\n]+|\bbut\b|\binstead\b(?!\s+of)", text)
    return [part.strip(" ,:-") for part in parts if part.strip(" ,:-")]


def plan(prompt: str, capability: str = "auto", has_evidence: bool = True) -> TaskPlan:
    from audit_agent.agent import chat_inputs
    text, prefixed = split_prompt(prompt)
    capability = capability if capability and capability != "auto" else (prefixed or "auto")
    lowered = " ".join(text.casefold().split())
    clauses = _clauses(text.casefold())
    items = requested_items(text)

    wanted_files = deliverables(prompt)
    tables = chat_inputs.find_tables(_PREFERENCE_BLOCK.sub("", prompt or ""))  # the rows are inputs: they never steer the routing, but they can identify a capability

    def made(action: str, mode: str, reason: str, unsupported: str | None = None, outputs: list[str] | None = None) -> TaskPlan:
        given = list(outputs) if outputs else list(dict.fromkeys(spec["format"] for spec in wanted_files))
        return TaskPlan(action, mode, reason, text, items, capability, unsupported, (given or [None])[0], given, wanted_files)

    def reading(reason: str) -> TaskPlan:
        if re.search(r"\bcompare\b", lowered):
            return made("compare", "document_inspection", reason)
        if items or re.search(r"\bextract\b", lowered):
            return made("extract", "document_inspection", reason)
        if "?" in text:
            return made("question", "document_inspection", reason)
        return made("inspect", "document_inspection", reason)

    negated = declines_reconciliation(lowered)
    affirmative = [c for c in clauses if not declines_reconciliation(c) and not re.search(rf"\b{_NEGATION}\b", _DESCRIBED.sub(" ", c))]
    is_read = bool("?" in text or any(_READ_VERB.search(c) or _QUESTION_START.search(c) for c in affirmative))

    if not negated:
        for clause in affirmative:  # GST and ROU requests are checked first: "reconcile GSTR-2B" must not become a bank reconciliation
            if _QUESTION_START.search(clause) and not (_IMPERATIVE_DO.search(clause) and "?" not in text):
                continue
            found = capabilities.explicit(clause, ("rou", "gst_1_3b", "gst_2b"))
            if found:
                return made(found.action, "general", "finance_request")
        for clause in affirmative:
            if _QUESTION_START.search(clause) and not (_IMPERATIVE_DO.search(clause) and "?" not in text):
                continue
            if any(pattern.search(clause) for pattern in _RECONCILE):
                return made("reconcile", "reconciliation", "reconciliation_request")
    for clause in affirmative:
        if _QUESTION_START.search(clause):
            continue
        found = capabilities.explicit(clause, ("duplicates", "anomalies", "sample", "profile"))
        if found:
            return made(found.action, found.mode, "procedure_request")
    for clause in affirmative:
        if _QUESTION_START.search(clause):
            continue
        label = capabilities.unsupported_task(clause)
        if label:
            return made("unsupported_task", "general", "no_engine", label)
    if not negated and capability == "auto" and _ASKS_FOR_WORK.search(lowered):
        # Nothing was asked for by name. Facts or tables the message itself states may identify the capability; a file's type or name never does.
        stated = capabilities.inferred(text, tables)
        if len(stated) == 1:
            return made(stated[0].action, stated[0].mode, "facts_in_message")
        if len(stated) > 1:
            return made("clarify", "general", "ambiguous_facts")
    for clause in affirmative:
        stripped = strip_sources(clause)
        wanted = output_kinds(stripped)
        if (any(p.search(stripped) for p in _FILE_REQUESTS) or _UNSUPPORTED[0][1].search(stripped)
                or _DELIVERABLE.search(stripped.casefold())) and wanted:
            return made("generate", "general", "file_request", outputs=wanted)
        for kind, pattern in _UNSUPPORTED[1:]:
            if pattern.search(clause):
                return made("export_unsupported", "general", "unsupported_output", kind)

    names_document = bool(_DOCUMENT_NOUN.search(lowered))
    if is_read and (has_evidence or names_document):
        return reading("read_request")
    if negated:
        return made("chat", "general_no_reconciliation", "procedure_declined")
    if capability != "auto":
        mode = CAPABILITY_MODES.get(capability, "general")
        reason = "capability_with_bare_command" if _BARE_COMMAND.search(lowered) else "selected_capability"
        if mode == "document_inspection":
            return reading(reason)
        action = {"reconciliation": "reconcile", "profiling": "profile", "sampling": "sample"}.get(mode, mode)
        return made(action, mode, reason)
    if _BARE_COMMAND.search(lowered):
        return made("clarify", "general", "no_action_named")
    if has_evidence and items:
        return reading("items_requested")
    return made("chat", "general", "general_request")
