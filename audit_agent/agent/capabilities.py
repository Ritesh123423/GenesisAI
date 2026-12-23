"""The capabilities the central assistant can use, registered in one place.

GenesisAI has one chat. Engines (reconciliation, GST, lease calculations, duplicate detection, anomaly review, sampling, data analysis,
document inspection) are capabilities the orchestrator selects from the user's request; they are never separate workflows. A capability
registers here what it is called, the wording that asks for it, the facts that identify it when the user states facts without naming
it, what inputs it needs, and (once the assistant is built) its handler. The router, the input checks and the "what can you do" answer
all read this one table, so a new capability is one ``register`` call and the routing code is not copied.

Order of authority for choosing a capability (the router applies it): the user's explicit wording; then facts or tables the message itself
states; then a capability selected in the interface. Response preferences, filenames, file types and evidence selected in earlier turns
never choose a capability.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Callable

POLITE = (r"(?:(?:please|kindly|now|then|also|just|only|simply|rather|instead|can you|could you|would you|will you|"
          r"i want you to|i need you to|i would like you to|i want to|i need to|let'?s)\s+)*")
ACT = r"(?:prepare|create|generate|compute|calculate|build|make|run|do|work\s+out|give\s+me|i\s+need|need|produce|reconcile|match|compare)"


@dataclass
class Capability:
    action: str                                   # the plan action this capability handles
    label: str                                    # what it is called in an answer
    summary: str                                  # the inputs it needs, in words (follow-ups and the menu)
    needs: str = "none"                           # "tables" | "facts_or_tables" | "table_pair" | "documents" | "none"
    mode: str = "general"                         # the task mode (tool restriction) when it is chosen
    intent: tuple[re.Pattern, ...] = ()           # explicit wording that asks for it, matched per clause
    facts: Callable[[str, list[Any]], bool] | None = None  # True when the message states facts or tables only this capability can use
    result: str = ""                              # result contract: "finance", "reconciliation", "analysis", "documents"
    handler: Callable[..., Any] | None = None     # bound by the assistant
    extra: dict[str, Any] = field(default_factory=dict)


_REGISTRY: dict[str, Capability] = {}


def register(capability: Capability) -> Capability:
    _REGISTRY[capability.action] = capability
    return capability


def get(action: str | None) -> Capability | None:
    return _REGISTRY.get(action or "")


def bind(action: str, handler: Callable[..., Any]) -> None:
    _REGISTRY[action].handler = handler


def all_capabilities() -> list[Capability]:
    return list(_REGISTRY.values())


def explicit(clause: str, actions: tuple[str, ...] | None = None) -> Capability | None:
    """The first capability whose registered wording matches the clause."""
    for capability in _REGISTRY.values():
        if actions is not None and capability.action not in actions:
            continue
        if any(pattern.search(clause) for pattern in capability.intent):
            return capability
    return None


def inferred(text: str, tables: list[Any]) -> list[Capability]:
    """Capabilities identified by what the message states (facts or tables), when no wording named one."""
    return [c for c in _REGISTRY.values() if c.facts and c.facts(text, tables)]


# ------------------------------------------------------------------ fact signatures

def _lease_facts(text: str, tables: list[Any]) -> bool:
    from audit_agent.agent import chat_inputs as ci
    from audit_agent.finance import inputs as finance_inputs
    for table in tables:
        cols = finance_inputs.match_columns(table.columns, finance_inputs.LEASE_SPEC)
        if all(f in cols for f in finance_inputs.LEASE_REQUIRED) and ("end" in cols or "tenure" in cols):
            return True
    if not re.search(r"\blease|\brent(?:al)?\b|\bibr\b|right[- ]of[- ]use|ind\s?as\s?116", text, re.I):
        return False
    scratch = ci.Inputs()
    ci.lease_facts(text, scratch, "probe")
    found = {("rent" if f == "rent_unqualified" else f) for f in scratch.facts if f in (*ci.LEASE_FIELDS, "rent_unqualified")}
    return len(found) >= 3 and bool({"ibr", "timing"} & found)


def _gst_1_3b_facts(text: str, tables: list[Any]) -> bool:
    from audit_agent.agent import chat_inputs as ci
    rows, _ = ci.stated_returns(text)
    if {r["role"] for r in rows} == {"3b", "1"}:
        return True
    roles = {ci.table_role("gst_1_3b", t) for t in tables}
    return {"3b", "1"} <= roles


def _gst_2b_facts(text: str, tables: list[Any]) -> bool:
    from audit_agent.agent import chat_inputs as ci
    return {"2b", "books"} <= {ci.table_role("gst_2b", t) for t in tables}


def _bank_facts(text: str, tables: list[Any]) -> bool:
    from audit_agent.agent import chat_inputs as ci
    return {"book", "bank_statement"} <= {ci.table_role("bank", t) for t in tables}


# ------------------------------------------------------------------ what exists

register(Capability("rou", "calculate an Ind AS 116 lease schedule", "the lease start date, end date or term, monthly rent, IBR, whether rent is paid in advance or arrears, "
                    "and the reporting date (written in the message, pasted as a lease table, or in an attached lease register)", "facts_or_tables",
                    intent=(re.compile(r"^\W*(?:rou|ind\s?as\s?116)\b|" + ACT + r"\b[^.?!]{0,60}?\b(?:rou\b|right[- ]of[- ]use|ind\s?as\s?116|"
                                       r"lease\s+(?:schedule|liability|accounting|amorti[sz]ation|workpaper|working(?:\s*paper)?|calculation|computation)|amorti[sz]ation\s+schedule\s+for\s+(?:a|the)\s+lease|(?:work\s*paper|working\s*paper|workpaper|schedule)\s+for\s+(?:a|the|this|my|our)\s+lease)"),),
                    facts=_lease_facts, result="finance"))
register(Capability("gst_1_3b", "reconcile GSTR-1 with GSTR-3B", "the GSTR-1 and GSTR-3B summaries: GSTIN, month, taxable value, IGST, CGST and SGST for each "
                    "(attached files, pasted tables, or figures written in the message)", "facts_or_tables",
                    intent=(re.compile(r"gstr[- ]?1\b[^.?!]{0,60}?(?:\bvs\.?\b|versus|v/s|against|with|and|to|/)[^.?!]{0,30}?(?:gstr[- ]?)?3b\b|"
                                       r"\b3b\b[^.?!]{0,40}?(?:\bvs\.?\b|versus|v/s|against|with|and)[^.?!]{0,30}?gstr[- ]?1\b|\b1\s*(?:vs\.?|v/s|versus)\s*3b\b"),),
                    facts=_gst_1_3b_facts, result="finance"))
register(Capability("gst_2b", "reconcile GSTR-2B with the purchase register", "the GSTR-2B download and the purchase register as invoice rows "
                    "(supplier GSTIN, invoice number, date, taxable value, tax), attached or pasted; totals are not enough", "facts_or_tables",
                    intent=(re.compile(r"gstr[- ]?2b[^.?!]{0,70}?(?:purchase|books?|register|\bpr\b|ledger)|(?:purchase\s+register|books?|\bpr\b)[^.?!]{0,50}?"
                                       r"(?:\bvs\.?\b|versus|v/s|against|with|and)[^.?!]{0,30}?\b(?:gstr[- ]?)?2b\b|\b2b\s+(?:reco|reconciliation)\b|\bitc\s+reconciliation\b"),),
                    facts=_gst_2b_facts, result="finance"))
register(Capability("reconcile", "reconcile a bank book against a bank statement", "the bank book and the bank statement, each with a date, a reference or description "
                    "and an amount on every row (two attached Excel or CSV files, or two pasted tables); balances alone are not enough", "table_pair",
                    mode="reconciliation", facts=_bank_facts, result="reconciliation"))
register(Capability("duplicates", "find duplicate payments", "a table of payments or transactions (Excel or CSV attached, or pasted rows)", "tables", mode="duplicates",
                    intent=(re.compile(r"\b(?:find|detect|identify|flag|check\s+for|look\s+for|search\s+for|run|test\s+for)\b[^.?!]{0,30}?"
                                       r"\bduplicat\w*(?:\s+(?:payments?|transactions?|entr(?:y|ies)|invoices?|records?|rows?|vouchers?|references?))?"
                                       r"(?!\s+(?:clause|wording|section|paragraph|term))|\bduplicate\s+payment\s+(?:detection|check|test)\b|\brepeated\s+payments?\b"),),
                    result="analysis"))
register(Capability("anomalies", "review a table for anomalies and Benford's law", "a table with an amount column (Excel or CSV attached, or pasted rows)", "tables", mode="anomalies",
                    intent=(re.compile(r"\bbenford\b|\b(?:find|detect|identify|flag|check\s+for|look\s+for|run|perform|test\s+for)\b[^.?!]{0,30}?"
                                       r"\b(?:anomal\w*|outliers?|unusual\s+(?:transactions?|entr(?:y|ies)|payments?|postings?|amounts?))"),), result="analysis"))
register(Capability("sample", "select an audit sample", "the population as a table (Excel or CSV attached, or pasted rows) and the sample size or method if you have one", "tables",
                    mode="sampling",
                    intent=(re.compile(r"\b(?:select|draw|pick|take|choose|generate|create|prepare|perform|run|extract)\b[^.?!]{0,20}?"
                                       r"\b(?:an?\s+)?(?:audit\s+|random\s+|statistical\s+|monetary[- ]unit\s+)?sampl(?:e\s+of\b|ing\b|e\b(?=\s*(?:$|from)))|"
                                       r"\baudit\s+sampl(?:e|ing)\b(?!\s+(?:agreement|contract|document|report))"),), result="analysis"))
register(Capability("profile", "review data quality and profile a table", "a table (Excel or CSV attached, or pasted rows)", "tables", mode="profiling",
                    intent=(re.compile(r"^" + POLITE + r"profile\b|\bdata\s+(?:quality\s+(?:review|check|profile|report)|profiling)\b|\bprofile\s+the\s+(?:data|dataset|file|ledger)\b"),),
                    result="analysis"))
register(Capability("analysis", "analyse a table (totals, top items, comparisons, files in Word, Excel, PowerPoint, PDF, CSV)", "a table (Excel or CSV attached, or pasted rows)", "tables",
                    mode="general", result="analysis"))
register(Capability("document", "read, summarise and extract facts from documents", "an attached document (PDF, Word, text, scanned image)", "documents",
                    mode="document_inspection", result="documents"))

# Work with no engine in GenesisAI. A request for it is answered honestly instead of being sent to a general answer that could invent a result.
UNSUPPORTED_TASKS = (
    ("an income tax or advance tax computation", r"\b(?:income|advance)\s+tax\s+(?:computation|calculation|liability|working)\b|\btax\s+computation\b"),
    ("a TDS computation or return", r"\btds\s+(?:computation|calculation|return|working)\b"),
    ("a fixed asset register or depreciation schedule for assets", r"\bfixed\s+asset\s+(?:register|schedule|depreciation)\b|\bdepreciation\s+(?:schedule|calculation|working)\s+for\s+(?:the\s+)?(?:fixed\s+)?assets?\b"),
    ("a loan EMI or repayment schedule", r"\bemi\b|\bloan\s+(?:repayment|emi)\s+(?:schedule|calculation)\b"),
    ("a payroll or salary computation", r"\b(?:payroll|salary)\s+(?:computation|calculation|working|sheet)\b"),
    ("a trial balance, balance sheet or cash flow statement", r"\b(?:trial\s+balance|balance\s+sheet|cash\s+flow\s+statement|financial\s+statements?)\b"),
    ("a deferred tax or NPV or IRR calculation", r"\bdeferred\s+tax\b|\bnpv\b|\birr\b|\bnet\s+present\s+value\b|\binternal\s+rate\s+of\s+return\b"),
)
_UNSUPPORTED_VERB = re.compile(r"^" + POLITE + r"(?:calculate|compute|prepare|create|generate|draft|build|work\s+out|run|do|make|give\s+me|i\s+need|need|produce)\b")


def unsupported_task(clause: str) -> str | None:
    """The label of work no engine exists for, when the clause asks for it as a task (never for a question about a document)."""
    if not _UNSUPPORTED_VERB.search(clause):
        return None
    for label, pattern in UNSUPPORTED_TASKS:
        if re.search(pattern, clause, re.I):
            return label
    return None


# ------------------------------------------------------------------ input checks and the menu

def menu() -> str:
    names = ("rou", "gst_1_3b", "gst_2b", "reconcile", "duplicates", "anomalies", "sample", "profile", "analysis", "document")
    return "\n".join(f"- {_REGISTRY[n].label[:1].upper()}{_REGISTRY[n].label[1:]}: needs {_REGISTRY[n].summary}" for n in names if n in _REGISTRY)


@dataclass
class TurnInputs:
    """What one chat turn supplies, kept as separate inputs so none of them can stand in for another."""

    words: str                      # the user's request, without pasted rows and without interface preferences
    tables: list[Any]               # tables pasted in the message
    evidence_ids: list[str]         # files selected for this turn (or carried by the session)
    file_names: list[str]
    tabular_files: bool             # every selected file is a table
    pending: dict[str, Any] | None  # the question this session is waiting on, if any
    preferences: str = ""           # response style only; never used to choose a capability


def missing_input(capability: Capability, turn: TurnInputs) -> str | None:
    """A focused follow-up when the inputs a capability needs are absent; None when the inputs may be enough for it to start."""
    if capability.needs == "tables" and not turn.tabular_files and not turn.tables:
        have = (f" The selected file(s) ({', '.join(turn.file_names[:3])}) are not tables I can read." if turn.file_names else " No file is attached and no table was pasted.")
        return f"To {capability.label} I need {capability.summary}.{have} Nothing was run and no file has been created."
    if capability.needs in {"table_pair", "facts_or_tables"} and not (turn.tabular_files or turn.tables or (capability.facts and capability.facts(turn.words, turn.tables))):
        return f"To {capability.label} I need {capability.summary}. Nothing was run and no file has been created."
    return None
