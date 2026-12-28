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
_PREFERENCE_BLOCK = re.compile(r"\n\s*\[response preferences:(.*)\]\s*\Z", re.IGNORECASE | re.DOTALL)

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


def typed(prompt: str) -> str:
    """What the user typed, without the preferences the page adds to every message ("… Engagement context: … FY 2026 Q3")."""
    return _PREFERENCE_BLOCK.sub("", prompt or "").strip()


def page_preferences(prompt: str) -> str:
    """The preferences the page added: how the model should word its answer, never part of the request."""
    m = _PREFERENCE_BLOCK.search(prompt or "")
    return " ".join(m.group(1).split()) if m else ""


def split_prompt(prompt: str) -> tuple[str, str | None]:
    """Remove interface additions; return the user's words and any capability prefix."""
    text = typed(prompt)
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


# ------------------------------------------------------------------------------------------ "check everything": a full review
#
# "Analyse these statements and client data fully and prepare the audit workpapers", "in files ka poora audit karo",
# "सभी फाइलों की पूरी जाँच करो": the work is named only in general, so every procedure that fits the files is run
# (workpapers/full_review.py). A request for one area, one procedure or one fact keeps its own route.

@dataclass
class FullReview:
    text: str                                   # what the message asks for beyond "look at everything", in plain English words: the status rules hold the reply to it
    limits: Any = None                          # workpapers.analytical.Limits: what the user calls a large change
    period_end: Any = None                      # the date the period ends, when the message gives it
    period_start: Any = None                    # and the date it begins
    kinds: list[str] = field(default_factory=list)      # only these kinds of document were asked for; empty means every file
    formats: list[str] = field(default_factory=list)    # Word, PDF … asked for as well as the workbook
    unknown: list[str] = field(default_factory=list)    # words that could not be read (Hindi words outside the list below)
    own: str = ""                               # the message as it was typed
    beyond: list[str] = field(default_factory=list)     # asked for as well, and nothing here does it (_BEYOND)
    strong: bool = True                         # False: only the financial statements are named ("analyse the balance sheet"), which the statements team takes when it can


_HINDI = {  # Devanagari words as the plain word they stand for; an empty one carries no meaning of its own
    "all": "सभी सब सारे सारी सारा समस्त प्रत्येक हर सबकुछ कुछ", "full": "पूरा पूरी पूरे पूर्ण संपूर्ण विस्तृत विस्तार", "check": "जांच जांचो जांचें चेक देखो देखें देखिए देख परखो सत्यापन सत्यापित",
    "analyse": "विश्लेषण एनालिसिस", "review": "समीक्षा रिव्यू अवलोकन", "audit": "ऑडिट आडिट लेखापरीक्षा अंकेक्षण लेखा-परीक्षा", "workpapers": "वर्कपेपर वर्कपेपर्स वर्किंग-पेपर कार्यपत्र कार्यपत्रक",
    "working": "वर्किंग", "papers": "पेपर पेपर्स", "letter": "पत्र चिट्ठी खत", "files": "फाइल फाइलें फाइलों फाइलो फाईल फाईलों फाईलें", "data": "डेटा डाटा आंकड़े आंकड़ों जानकारी", "documents": "दस्तावेज दस्तावेजों कागज कागजात कागजों डॉक्यूमेंट डॉक्यूमेंट्स",
    "records": "रिकॉर्ड रिकॉर्ड्स रिकॉर्डों रिकार्ड रिकार्डों रेकॉर्ड अभिलेख अभिलेखों", "books": "बही बहीखाता बहीखाते बहियों बुक्स", "accounts": "खाते खातों खाता लेखा हिसाब हिसाब-किताब", "financial": "वित्तीय फाइनेंशियल", "statements": "विवरण विवरणों विवरणी स्टेटमेंट स्टेटमेंट्स",
    "client": "ग्राहक क्लाइंट", "company": "कंपनी", "prepare": "तैयार बनाओ बनाएं बनाइए बना बनाकर बनाना", "do": "करो करें कीजिए कर करके करना करनी दो दीजिए दे चाहिए", "errors": "गलती गलतियां गलतियों त्रुटि त्रुटियां त्रुटियों गड़बड़ी गड़बड़ गलत खामी खामियां", "any": "कोई किसी", "what": "क्या", "both": "दोनों", "report": "रिपोर्ट", "right": "सही", "change": "बदलाव परिवर्तन अंतर फर्क", "limit": "सीमा",
    "purchase": "खरीद", "sales": "बिक्री", "register": "रजिस्टर", "payroll": "वेतन सैलरी पेरोल", "gst": "जीएसटी", "invoices": "बिल बिलों इनवॉइस", "show": "दिखाओ दिखाएं दिखाइए", "previous": "पिछले पिछला पिछली",
    "find": "खोजो ढूंढो ढूंढें निकालो निकालें पहचानो बताओ बताएं बताइए", "balance sheet": "बैलेंस-शीट तुलनपत्र", "sheet": "शीट", "balance": "बैलेंस शेष", "profit": "लाभ", "loss": "हानि", "trial": "ट्रायल", "ledger": "लेजर", "bank": "बैंक", "excel": "एक्सेल",
    "percent": "प्रतिशत फीसदी परसेंट", "lakh": "लाख", "crore": "करोड़", "thousand": "हजार", "above": "ज्यादा अधिक ऊपर", "rupees": "रुपये रुपए रुपया रूपये", "year": "वर्ष साल", "or": "या", "and": "और एवं तथा व",
    "": "की का के को से में पर भी ये यह इन इस इसका इसकी इनका इनकी इसमें इनमें इसे इन्हें इनको इसको जो है हैं हो कृपया मुझे मेरे मेरी मेरा हमें हमारे हमारी हमारा जी तो ही साथ लिए एक अब फिर बाद दिए गए दी गई संलग्न अटैच अपलोड किए किया वाले वाली ठीक तरह अच्छे अच्छी",
}


def _hindi_key(word: str) -> str:
    """Spellings that differ only in the dot below or the nasal sign ("जाँच", "जांच", "फ़ाइल") read as one."""
    return re.sub("[\u093c]", "", word).replace("\u0901", "\u0902").replace("\u0958", "\u0915").replace("\u095e", "\u092b").replace("\u095b", "\u091c").replace("\u095c", "\u0921").replace("\u095d", "\u0922")


_HINDI_WORDS = {_hindi_key(w): plain for plain, words in _HINDI.items() for w in words.split()}
_ROMAN = {  # Hinglish, word by word
    "all": "poora poori poore pura puri pure sara saara sari saari sare saare sab sabhi sabka sabki samast", "check": "jaanch janch jach jaach checking checked dekho dekhlo dekh dekhke dekhkar dekhna dekhiye parkho", "analyse": "vishleshan analysis analyze analyses analysing analyzing analysed anlaysis",
    "test": "testing tested", "verify": "verifying verification", "examine": "examining examination", "scrutinise": "scrutiny", "work": "kaam kam", "review": "samiksha rivew reviews reviewing", "audit": "auditing", "documents": "kagaz kagaj kagzat kagzaat kagajat dastavej dastavez docs papers document doc", "books": "khata khate bahi", "accounts": "hisab hisaab kitab lekha",
    "do": "karo kar kardo karna karein karen kare kijiye kijiyega karke karwao do de dedo dijiye dena chahiye karni karne kr kro krdo krna krke krke krdijiye", "prepare": "banao bana banado banade banaao banana banaiye taiyar taiyaar tayyar tayar ready", "find": "dhundo dhoondo dhundho nikalo nikaalo batao bata bataiye pata",
    "errors": "galti galtiyan galtiya galtiyaan gadbad gadbadi galat error mistake issue problem", "these": "ye yeh is iss in inn isko inko iska iski inka inki isme ismein inme inmein unka this that those it them",
    "both": "dono donon", "any": "koi kisi", "report": "riport", "and": "aur tatha evam", "above": "zyada jyada zyaada jyaada adhik upar", "letter": "chitthi chithi", "company": "kampani firm entity organisation organization business", "": "ka ki ke ko se me mein mei par pe bhi liye wagairah vagairah hai hain ho jo ek wala wale wali mujhe mere mera meri hume hamare zara jara bhai sir ji na toh to phir fir ab abhi please pls plz kindly kripya theek thik achhe ache kuch lo lena lijiye kahan kaha kidhar kahin bheji bheja bheje unki unke unko jitni jitna jitne isse inse",
}
_ROMAN_WORDS = {w: plain for plain, words in _ROMAN.items() for w in words.split()}
# English words too ("is everything right", "in these files"): Hinglish only beside a word that can be nothing else.
_ALSO_ENGLISH = frozenset("is in me to do par inn sari pure all pata analysis analyze analyses analysing analyzing analysed reviews reviewing auditing docs papers document doc error mistake issue problem ready checking checked testing tested verifying verification examining examination scrutiny this that those it them "
                          "firm entity organisation organization business please pls plz kindly check audit review rivew anlaysis".split())

_ACTS = {"analyse", "audit", "review", "check", "examine", "verify", "scrutinise", "scrutinize", "inspect", "vet", "assess", "evaluate", "test", "process"}
_MAKES = {"prepare", "make", "create", "do", "generate", "build", "draft", "produce", "give", "want", "need", "perform", "run", "conduct", "complete", "carry", "execute", "apply", "start", "finish", "provide"}
_TOTALITY = {"all", "full", "fully", "complete", "completely", "entire", "entirely", "whole", "every", "everything", "each", "thorough", "thoroughly", "comprehensive", "comprehensively", "detailed", "detail", "proper", "properly", "overall", "both", "applicable", "possible", "relevant",
             "end-to-end", "start-to-finish", "a-to-z", "total"}
_THINGS = {"files", "file", "data", "documents", "books", "records", "accounts", "client", "client's", "clients", "company", "company's", "attachments", "attached", "attachment", "uploaded", "pack", "folder", "zip", "email", "emails", "mail", "mails", "deck", "slides", "slide", "presentation", "ppt", "set", "evidence", "information", "details", "material", "these", "everything",
           "statements", "sheets", "workbook", "workbooks", "workbook", "excel", "engagement", "assignment"}
_PLURAL_PAPER = re.compile(r"\bwork(?:ing)?[\s-]*papers\b|\bwps\b|\baudit\s+(?:work(?:ing)?[\s-]*papers?|wps?|file|documentation|pack|papers?|workings?)\b")
_ONE_PAPER = re.compile(r"\bwork(?:ing)?[\s-]*papers?\b|\bwps?\b|\bworkings?\b")
_ALL_CHECKS = re.compile(r"\b(?:work|procedures?|checks?|tests?|tests?\s+of\s+details?)\b")
_FAULTS = re.compile(r"\b(?:something\s+(?:is\s+)?(?:off|odd|amiss)|errors?|mistakes?|issues?|problems?|exceptions?|discrepanc\w+|red\s+flags?|abnormal\w*|anomal\w+|irregularit\w+|wrong|inconsisten\w+|matters?|findings?)\b")
# Kinds of document a request may be limited to: the kinds workpapers/full_review.py sorts files into.
_DOCUMENT_KINDS = (
    ("financial statements", r"\bfinancial\s+(?:statements?|results?)\b|\bfinancials\b|\bfs\b|\bbalance\s*sheets?\b|\bbs\b|\bprofit\s+(?:and\s+)?loss\b|\bpl\b|\bp\s*(?:&|and|n)?\s*l\b|\bpnl\b|\bincome\s+statements?\b|\bcash\s*flow\s+statements?\b|\bfinal\s+accounts\b|\bannual\s+(?:accounts|report)\b"),
    ("trial balance", r"\btrial\s+balances?\b|\btb\b"), ("general ledger", r"\b(?:general\s+)?ledgers?\b|\bgl\b|\bday\s*books?\b|\bjournals?\b"), ("bank statement", r"\bbank\s+(?:statements?|accounts?)\b|\bpass\s*books?\b"),
    ("bank or cash book", r"\b(?:bank|cash|petty\s+cash)\s*books?\b"), ("salary register", r"\b(?:salary|payroll|wages?|pay)\s+(?:registers?|sheets?|data|files?|statements?)\b|\bpayroll\b"),
    ("fixed asset register", r"\b(?:fixed\s+)?assets?\s+registers?\b|\bfar\b"), ("GSTR-2B", r"\bgstr[\s-]*2[ab]?\b|\b2b\b"), ("GST return", r"\bgst\s+returns?\b|\bgstr[\s-]*(?:1|3b)\b"),
    ("purchase register", r"\bpurchases?\s+(?:registers?|books?)\b"), ("sales register", r"\bsales?\s+(?:registers?|books?)\b"), ("invoice", r"\b(?:tax\s+)?invoices?\b|\bbills?\b"),
    ("loan agreement", r"\bloan\s+(?:agreements?|documents?|deeds?|papers?)\b|\bsanction\s+letters?\b"), ("agreement", r"\bagreements?\b|\bcontracts?\b|\bdeeds?\b"),
)
_NOT_BROAD = re.compile(r"\b(?:against|versus|vs|compare\w*|compar\w+|reconcil\w*|reco|summari[sz]\w*|summary|translate|convert|extract|explain|clean|list|total|top|how\s+(?:much|many|do|does|should|to|can)|what\s+(?:is|are|does|do|was)|same\s+format|"
                        r"last\s+year'?s?\s+(?:format|working|workpaper)|py\s+(?:format|working|workpaper)|as\s+per|draft\w*|letter|memo|(?<!this )(?<!these )(?<!the )(?<!attached )email|only|just|instead)\b")
_SAYS_SO = re.compile(r"\b(?:is|was|were|are|has\s+been|have\s+been)\s+(?:now\s+|already\s+)?(?:complete|completed|done|finished|over|pending|due)\b|\bshall\b|^thanks?\b")
_ONE_STUDY = re.compile(r"\b(?:varian\w+|movements?|fluctuat\w+|trends?|ratios?|horizontal|vertical|common[\s-]size|comparative|sampl\w+)\b")
_OUTPUT_AS = re.compile(r"\b(?:word|excel|pdf|ppt|powerpoint|docx|xlsx)\s+(?:files?|documents?|format|sheets?|workbooks?|reports?)\b")
_BARE = frozenset("audit review check analyse do start perform conduct run carry out begin please can could you the a an it this that these them all for me my us our now just simply kindly quickly ok okay so go ahead and also full again once more properly".split())
_LEAD_IN = re.compile(r"(^|[.;!?\n]\s*|\b(?:please|can\s+you|could\s+you|to|i|we)\s+)(?:(?:ok|okay|so|now|just|simply|go\s+ahead(?:\s+and)?)[\s,]+)+(?=[a-z])")   # "ok, just audit it"
_QUESTION_WORDS = re.compile(r"^(?:what|which|who|whom|whose|when|where|why|how|is|are|was|were|does|did|has|have|kya|kaun\w*|kaise|kyun?|kitn\w*|kab|should|may|might|do\s+(?:i|we|you|they))\b")
_WHAT_IS_WRONG = re.compile(r"^(?:is|are)\s+(?:everything|all|these|this|the\s+(?:files?|data|books|accounts|records|documents))\b.{0,40}\b(?:right|correct|ok|okay|fine|in\s+order|wrong|errors?|sahi|theek)\b|"
                            r"^(?:what(?:'s)?|kya|any|koi|(?:are|is)\s+there|do\s+you\s+(?:see|find))\b(?=.*\b(?:wrong|errors?|issues?|problems?|mistakes?|discrepanc\w+|exceptions?|galat)\b)(?=.*\b(?:these|this|files?|data|books|accounts|records|documents|everything)\b)")

_PERCENT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per\s*cent\b|percent\b|percentage\b|pct\b|pc\b)", re.I)
_RUPEES = re.compile(r"(?P<mark>rs\.?|inr|npr|₹|rupees?)?\s*(?P<number>\d[\d,]*(?:\.\d+)?)\s*(?P<scale>lakhs?|lacs?|crores?|cr|thousands?|k|hazaa?r|l)?\b(?!\s*(?:%|per\s*cent|percent|pct))(?P<after>\s*(?:rupees?|rs)\b)?", re.I)
_LIMIT_WORDS = re.compile(r"\b(?:threshold|materiality|material|limit|cut-?off\s+of|flag\w*|above|over|exceed\w*|beyond|greater|more\s+than|at\s+least|minimum|changes?|variances?|movements?|zyada|jyada|zyaada|upar|adhik|se\s+zyada)\b|[>≥]", re.I)
_OTHER_RATE = re.compile(r"\b(?:residual|salvage|scrap|interest|pf|esi|gst|igst|cgst|sgst|tds|tax|depreciation|dep|discount|margin|commission|sample|cash|40a)\b", re.I)
_ANY_AMOUNT = re.compile(r"\b(?:regardless\s+of|whatever|any|irrespective\s+of|no\s+minimum)\s+(?:the\s+)?amounts?\b|\b(?:percent(?:age)?|%)\s+(?:only|alone)\b", re.I)
_EITHER = re.compile(r"\b(?:or|ya|either|whichever)\b", re.I)
_SCALES = {"l": 1e5, "lakh": 1e5, "lac": 1e5, "crore": 1e7, "cr": 1e7, "thousand": 1e3, "k": 1e3, "hazar": 1e3, "hazaar": 1e3}


def _limits(text: str) -> tuple[Any, str]:
    """What the message calls a large change, and the message without those words. Rates of other things (5% residual value) are left alone."""
    from audit_agent.workpapers.analytical import Limits
    limits = Limits()
    spans: list[tuple[int, int]] = []
    found_percent = found_amount = False
    clauses = [(m.start(), m.end()) for m in re.finditer(r"[^.;\n]+(?:\.(?=\d)[^.;\n]+|(?<=\brs)\.[^.;\n]+|(?<=\bRs)\.[^.;\n]+)*", text)] or [(0, len(text))]
    for begin, end in clauses:
        clause = text[begin:end]
        if not _LIMIT_WORDS.search(clause):
            continue
        percent = next((m for m in _PERCENT.finditer(clause) if not _OTHER_RATE.search(clause[max(0, m.start() - 25):m.start()] + " " + re.split(r"[,;]|\band\b|\bor\b", clause[m.end():m.end() + 18])[0])), None)
        amount = None
        for m in _RUPEES.finditer(clause):
            value = float(m.group("number").replace(",", ""))
            scale = _SCALES.get(re.sub(r"s$", "", (m.group("scale") or "").casefold()), 1.0)
            marked = bool(m.group("mark") or m.group("scale") or m.group("after"))
            year = re.fullmatch(r"(?:19|20)\d\d", m.group("number")) and not marked
            dated = re.match(r"\s*[-/.]\s*\d|\s*(?:st|nd|rd|th)?\s*(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", clause[m.end("number"):], re.I) or re.search(r"\d\s*[-/.]\s*$", clause[:m.start("number")])
            if (marked or value >= 1000 and "," in m.group("number") or value >= 1000 and percent) and not year and not dated and not _OTHER_RATE.search(clause[max(0, m.start() - 20):m.start()]):
                amount = (m, value * scale)
                break
        if percent and not found_percent:
            limits.percent, limits.stated, found_percent = float(percent.group(1)), True, True
            spans.append((begin + percent.start(), begin + percent.end()))
        if amount and not found_amount:
            limits.amount, limits.stated, found_amount = amount[1], True, True
            spans.append((begin + amount[0].start(), begin + amount[0].end()))
        if percent and amount:
            low, high = sorted((percent.span(), amount[0].span()))
            limits.either = bool(_EITHER.search(clause[low[1]:high[0]]) or re.search(r"\beither\b|\bwhichever\b", clause, re.I))
        if percent and _ANY_AMOUNT.search(clause):
            limits.amount, limits.either = 0.0, False
    out = text
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + " " * (b - a) + out[b:]
    return limits, out


def _asks_what_is_wrong(clause: str) -> bool:
    """"Is everything right in these files?", "kya in files mein koi galti hai?": a question that asks for the whole check."""
    return bool(_WHAT_IS_WRONG.search(clause))


def _plain_review_words(text: str) -> tuple[str, list[str]]:
    """The message word by word in plain English, whatever mix of English, Hinglish and Hindi it is written in, and the words left unread."""
    from audit_agent.agent import request_reader
    known = _ACTS | _MAKES | _TOTALITY | _THINGS | {"errors", "find", "financial", "financials", "statements", "both", "any", "what", "what's", "balance", "sheet", "ledger", "workpaper", "workpapers", "working", "papers", "procedures", "analytical"}
    from audit_agent.workpapers import asked
    usual = known | asked._PLAIN | asked._SOURCES | request_reader.PLAIN | set(request_reader.VOCABULARY)
    out, unread = [], []
    text = re.sub(r"\bend[\s-]+to[\s-]+end\b", "end-to-end", re.sub(r"\ba\s*(?:-|to|\s-\s)+\s*z\b", "a-to-z", re.sub(r"\bstart[\s-]+to[\s-]+(?:finish|end)\b", "start-to-finish", text.casefold())))
    text = re.sub(r"\bp\s*(?:&|n|and)\s*l\b", "profit and loss", text)
    text = re.sub(r"\u0915\u093e\u0930\u094d\u092f[\s-]+(?=\u092a\u0924\u094d\u0930)", "\u0915\u093e\u0930\u094d\u092f", text)   # "karya patra" in two words is the working paper, not a letter
    hinglish = any(w in _ROMAN_WORDS and w not in _ALSO_ENGLISH for w in re.findall(r"[a-z]+", text)) or bool(re.search(r"[\u0900-\u097f]", text))
    for token in re.findall(r"[\u0900-\u097f]+(?:-[\u0900-\u097f]+)*|[a-z0-9][a-z0-9'/%-]*|[.,;:?!\n]+", text):
        if re.match(r"[\u0900-\u097f]", token):
            plain = _HINDI_WORDS.get(_hindi_key(token))
            if plain is None:
                unread.append(token)
            elif plain:
                out.append(plain)
        elif not re.match(r"[a-z0-9]", token):
            out.append(token.strip("\n") or ".")
        elif token in ("is", "in", "me", "to", "do", "par", "inn", "sari", "pure", "pata") and not hinglish:
            out.append(token)
        elif token in _ROMAN_WORDS:
            out.append(_ROMAN_WORDS[token])
        elif token in usual or len(token) < 4:
            out.append(request_reader.SHORT_FORMS.get(token, token))
        else:
            word = request_reader.SHORT_FORMS.get(token)
            if word is None:  # a misspelling of a word this request can be made of comes before one of an audit area
                limit = 1 if len(token) <= 6 else 2
                near = sorted((request_reader._distance(token, w, limit), w) for w in known if abs(len(w) - len(token)) <= limit)
                word = near[0][1] if near and near[0][0] <= limit and (len(near) == 1 or near[1][0] > near[0][0]) else token
            out.append(word)
    return re.sub(r"\s+([.,;:?!])", r"\1", " ".join(w for w in out if w)), unread


def document_kinds(text: str) -> list[str]:
    """The kinds of document a message names, "bank book" taken out before "books" can be read as anything else."""
    return [kind for kind, pattern in _DOCUMENT_KINDS if re.search(pattern, text, re.I)]


# A sentence about the client rather than a request ("this is a manufacturing company in Pune").
_TELLS = re.compile(r"^(?:(?:hi|hello|dear|please|so|also|and|ok)\s+)*(?:this|it|these|that|the|our|my|we|i|they|he|she|client|company|here|attached)\b(?:(?!\b(?:want|need|require|should|must|please|tell|check|let)\b).)*?\b(?:is|are|was|were|has|have|had|am|attached|makes?|sells?|runs?|deals?|started|follows?|uses?)\b(?!.*\b(?:want|need|require|should|must)\b)", re.I)
_DEMANDS = re.compile(r"\b(?:explain|why|vouch|confirm|suggest|recommend|estimate|forecast|project|predict|translate|convert|draft|write|calculate|compute|post|pass|file|upload|obtain|physically|count)\b", re.I)
_BEYOND = (  # asked for in the words of a broad request, but not part of one
    ("sending it to someone: nothing leaves this computer, so please send the workbook yourself",
     r"\b(?:send|mail|e-?mail|forward|share|courier|whatsapp)\b(?!\s+(?:me|us|back|here)\b)[^.;,]{0,40}\b(?:to|with)\s+(?!(?:me|us)\b)\w+|\b(?:client|manager|partner|director|boss|team)\s+(?:to\s+)?(?:send|mail|e-?mail|forward)\b"),
    ("the materiality figure: it is a judgement for the auditor. The limit for a large change can be given in the message",
     r"\b(?:calculate|compute|determine|set|fix|work\s*out|decide|suggest|estimate|find|arrive\s+at)\b[^.;,]{0,25}\bmateriality\b|\bmateriality\s+(?:calculation|computation|working|workpaper)\b"),
    ("the audit report: the opinion is the auditor's own, and no report is drafted here", r"\b(?:draft|prepare|make|write|give|issue|create|need|want|generate|provide|finali[sz]e|and|with)\b[^.;,]{0,25}\b(?:audit(?:or'?s?)?\s+report|audit\s+opinion|caro)\b"),
    ("the letter, mail or presentation: only the working papers are made here",
     r"\b(?:draft|prepare|make|write|create|give)\s+(?:(?!and\b)[\w']+\s+){0,3}(?:letters?|memos?|e-?mails?|mails?|presentations?|ppts?|slides?)\b|\b(?:letter|memo|e-?mail|mail|presentation|ppt)\s+(?:(?!and\b)\w+\s+){0,2}(?:prepare|write|draft|make)\s+do\b"),
    ("signing or approving the papers: that is for the people named on them", r"\bsign(?:ed)?[\s-]*off\b|\bsign\s+(?:the|these|them)\b|\bapprove\s+(?:the|these|them)\b"),
)


def full_review(prompt: str) -> FullReview | None:
    """The request read as "look at everything", or None when it asks for something in particular."""
    from audit_agent.agent import request_reader
    from audit_agent.workpapers import asked
    from audit_agent.workpapers.readers import period_end_in, period_start_in
    own, _ = split_prompt(prompt)
    if not own.strip() or declines_reconciliation(own.casefold()):
        return None
    formats = [f for f in output_kinds(strip_sources(own)) if f not in ("xlsx", "csv")] if _DELIVERABLE.search(strip_sources(own).casefold()) else []
    limits, rest = _limits(own)
    plain, unread = _plain_review_words(rest)
    plain = _LEAD_IN.sub(r"\1", plain)
    clauses = [c.strip(" .,;:?!") for c in re.split(r"[.;?!\n]+|,\s+|\b(?:and|then|plus)\s+(?=(?:(?:also|then|please|finally)\s+)*(?:prepare|make|create|give|do|find|check|review|audit|analyse|verify|test|run|identify|tell|show|flag|list|also|draft|write|send|mail|email|share|forward|"
                                                          r"confirm|explain|reconcile|match|convert|compare|translate|calculate|compute|work\s+out|vouch|suggest|summari[sz]e|estimate|determine|decide|post|pass|file|upload|call|ask|get|obtain|let)\b)", plain)]
    # Hindi puts the verb last ("sab check karo aur letter bana do"): an "and" after a verb begins the next piece of work.
    clauses = [c.strip() for clause in clauses for c in re.split(r"(?:(?<=\bdo)|(?<=\bcheck)|(?<=\baudit)|(?<=\breview)|(?<=\bprepare)|(?<=\banalyse)|(?<=\bfind))\s+and\s+(?=.*\b(?:do|find|check|prepare|audit|verify|send|mail|tell)\b)", clause)]
    clauses = [c for c in clauses if c]
    for n in range(len(clauses) - 1, 0, -1):   # "check the trial balance, ledger and bank statement" is one clause with a list in it
        if document_kinds(clauses[n]) and document_kinds(clauses[n - 1]) and not set(re.findall(r"[a-z]+", clauses[n])) & (_ACTS | _MAKES | {"find", "tell", "flag", "show"}):
            clauses[n - 1] += " and " + clauses.pop(n)
    broad = strong = False
    left_over = takes = scoped = beyond_papers = False
    named: list[str] = []
    everything = False
    held: list[str] = []
    beyond = [label for label, words in _BEYOND if re.search(words, plain, re.I)]
    for clause in clauses:
        tokens = set(re.findall(r"[a-z][a-z'-]*", clause))
        whole = bool(tokens & _TOTALITY)
        kinds = document_kinds(clause)
        without_kinds = clause
        for _, pattern in _DOCUMENT_KINDS:
            without_kinds = re.sub(pattern, " ", without_kinds)
        things = set(re.findall(r"[a-z][a-z'-]*", _OUTPUT_AS.sub(" ", without_kinds))) & _THINGS
        area = bool(request_reader._AREA.search(without_kinds))
        particular = [k for k in asked.keys(without_kinds if len(kinds) > 1 else clause) if k != "contents"]
        other = {asked._stem(w) for w in re.findall(r"[a-z]{3,}", without_kinds)} - asked._PLAIN_STEMS - {asked._stem(w) for w in _ACTS | _MAKES | _TOTALITY | _THINGS | REVIEW_WORDS}
        many_papers = bool(_PLURAL_PAPER.search(clause))
        act = bool(tokens & _ACTS) or bool(re.search(r"\b(?:go|going|went|look|looking|work|scan|read|run)\s+(?:through|over|at|into|on)\b", clause))
        asks = bool(_QUESTION_WORDS.search(clause) or re.match(r"(?:have|did)\s+(?:you|we)\b", clause)) and not _asks_what_is_wrong(clause)
        core = re.split(r"\b(?:including|incl|along\s+with|as\s+well\s+as)\b", clause)[0]
        barred = bool(_NOT_BROAD.search(core)) and not _asks_what_is_wrong(clause) or bool(_SAYS_SO.search(clause)) or asks or bool(other & {"match", "tally", "agree"}) \
            or not act and not whole and bool(re.search(r"\b(?:send|resend|share|open|show|where)\b", clause))   # a file made before
        generic = things - {"these", "statements", "excel"}
        scoped_well = "everything" in tokens or whole and (bool(generic) or bool(tokens & {"audit", "review", "check"})) and bool(re.search(r"\b(?:including|especially|particularly|also)\b", clause))
        bare = bool(tokens & {"audit", "review", "check", "analyse"}) and tokens <= _BARE   # "do the audit", "audit kar do"
        inspecting = tokens & _ACTS == {"inspect"} and not whole      # "inspect this file" asks what it is
        statements_only = bool(kinds) and set(kinds) <= {"financial statements"}
        general = (
            many_papers and (tokens & (_MAKES | _ACTS) or len(tokens) <= 6)
            or _ONE_PAPER.search(clause) and (things - {"excel", "workbook", "client", "client's", "these"} or whole and things or kinds)
            or act and not inspecting and (things or kinds and (whole or statements_only or len(kinds) > 1) or whole and not kinds)
            or bare or re.fullmatch(r"(?:please\s+)?(?:do|finish|complete|perform|run)\s+everything(?:\s+please)?", clause)
            or tokens & (_MAKES | _ACTS) and whole and _ALL_CHECKS.search(clause)
            or re.search(r"\b(?:find|identify|detect|spot|search|highlight|report|list)\b", clause) and _FAULTS.search(clause) and (things or whole or kinds)
            or _asks_what_is_wrong(clause))
        if len(kinds) == 1 and not generic and not whole and not many_papers and not statements_only:
            general = False   # one listing named and nothing more ("check the salary register"): the working paper on that area
        if general and not barred and not ((area or particular) and not scoped_well) and (whole and (generic or not kinds) or many_papers or not other):
            broad = True
            strong = strong or whole or many_papers or "audit" in tokens
            takes = takes or many_papers or bool(generic) or not statements_only or whole and not _ONE_STUDY.search(clause)
            beyond_papers = beyond_papers or whole or bool(generic) or bare or bool(kinds)
            everything = everything or bool(things - {"statements", "these", "excel", "attached", "uploaded"}) or not kinds
            named += [k for k in kinds if k not in named]
            left_over = left_over or bool(other)
            if other or particular or area:
                held.append(clause)
        elif not _is_filler(clause, asked):
            held.append(clause)
            if (other and not area or _DEMANDS.search(clause)) and not particular and not _TELLS.search(clause) and not any(re.search(words, clause, re.I) for _, words in _BEYOND):
                beyond.append(f"“{clause}”: nothing in this reply answers it")
            scoped = scoped or area or bool(particular)
            left_over = left_over or bool(particular or other or barred or area)
    if not broad or left_over and not strong or scoped and not beyond_papers:   # "check prepaid and debtors and give workpapers" names its areas
        return None
    from audit_agent.agent.completion import wants_to_know
    if wants_to_know(plain) and not any(_asks_what_is_wrong(c) for c in clauses):
        return None
    end = period_end_in([own])
    return FullReview(". ".join(held), limits, end, period_start_in([own], end), [] if everything else named, formats, unread, own.strip(), beyond, strong=takes)


_ONLY_LIMITS = frozenset("""flag flags flagged mark highlight show above over beyond exceeding exceeds more greater higher than least at change changes variance variances movement movements threshold limit limits materiality level cut-off cutoff
percent percentage pct rs inr rupees lakh lakhs crore thousand and or either both use take with now again redo rerun run same try make set keep put change it to the a an of as is by for this only just please do instead then ok yes no any anything everything all
every these those them from previous last year years review check line lines item items if not but also so""".split())


def new_limits(prompt: str, again: bool = False) -> Any:
    """The limits of a message that says nothing else ("flag above 5% and Rs 50,000"), or None. ``again``: a review was made
    before in this conversation, so "use 20% instead" is about it too."""
    own, _ = split_prompt(prompt)
    limits, rest = _limits(own)
    if not limits.stated and again:
        limits, rest = _limits(f"flag above {own}")
    if not limits.stated:
        return None
    plain, unread = _plain_review_words(rest)
    return None if unread or set(re.findall(r"[a-z][a-z-]*", plain)) - _ONLY_LIMITS else limits


# Words a broad request is made of that name no piece of work of their own.
REVIEW_WORDS = frozenset("""full fully files complete completely thorough thoroughly comprehensive comprehensively entire entirely whole detail detailed proper properly overall applicable applies applied every each possible relevant thru whatever take together tie bring put scan point needful necessary required area areas cover covered covers off odd strange amiss fishy suspicious anything something nothing end-to-end start-to-finish everything
workpaper workpapers working workings papers paper documentation audit audits statutory internal yearly annual final procedure procedures checks test tests substantive analytical flag flagged threshold materiality material limit above over exceed exceeding beyond
greater least minimum changes change variance variances movement movements lakh lakhs crore thousand percent percentage rs rupees attached uploaded enclosed attachments client's company's firm engagement assignment pack folder email emails mail deck slides presentation evidence information material set
analyse audit review examine verify scrutinise scrutinize inspect vet assess evaluate process perform run conduct carry execute apply start finish generate build produce provide send want need errors mistakes issues problems exceptions discrepancies
abnormalities anomalies irregularities red flags findings identify detect spot highlight report into through over look going both either whichever year years previous last current comparison ended march financial statements ready quickly today asap urgent now soon just simply team manager partner senior seniors boss sir madam principal supervisor incharge colleague trainee
excel workbook sheet file index source sources row rows reference references conclusion separately one single
again once more wrong right correct report any both abnormal unusual whats what's which tell know let""".split())


def _is_filler(clause: str, asked: Any) -> bool:
    words = {asked._stem(w) for w in re.findall(r"[a-z]{3,}", clause)}
    return not words - asked._PLAIN_STEMS - {asked._stem(w) for w in REVIEW_WORDS} and not _NOT_BROAD.search(clause) and not _QUESTION_WORDS.search(clause)
