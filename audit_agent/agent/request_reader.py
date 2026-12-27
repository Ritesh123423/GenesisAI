"""What a chat message asks for, read the way an audit colleague would read it.

Every routing decision reads the message through this one place, so typos, short forms and Hinglish are handled
once for all of them:

1. ``normalise`` puts the words in plain form: "recievables" -> "receivables", "chk" -> "check", "BRS" -> "bank
   reconciliation", "bana do" -> "make", "galti" -> "errors", "phir se" -> "again".
2. ``read`` decides by the form of the sentence, not by single words: a thank-you, a question (it starts with a
   question word or ends with "?", unless it asks the assistant to do something), a request for audit work (an area
   of the accounts or the attached data, with something to be done to it), or a follow-up to work already done.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- vocabulary

AREAS = ("receivables receivable debtors debtor payables payable creditors creditor prepaid prepayments prepayment "
         "advances advance deposits deposit accruals accrued provisions provision inventory inventories stock stocks "
         "fixed assets asset ppe cwip intangibles depreciation amortisation amortization cash bank borrowings borrowing "
         "loans loan debentures interest investments investment capital equity reserves revenue sales turnover income "
         "expenses expense expenditure purchases purchase payroll salary salaries wages gratuity taxes tax gst tds lease "
         "leases grants subsidies liabilities trial balance ledger ledgers sheet profit loss petty").split()
VERBS = ("give make prepare create draft build generate provide send produce audit check verify test review examine "
         "vouch find detect identify analyse analyze compute recompute calculate recalculate reperform reconcile match "
         "compare redo rerun repeat summarise summarize list show split tabulate").split()
NOUNS = ("workpaper workpapers working workings schedule register listing summary analysis ageing breakup "
         "bifurcation reconciliation statement movement rollforward trend variance ratios ratio").split()
VOCABULARY = sorted(set(AREAS + VERBS + NOUNS + "errors mistakes discrepancies exceptions difference again also please".split()))

SHORT_FORMS = {
    "chk": "check", "chek": "check", "chekc": "check", "chck": "check", "wp": "workpaper", "wkp": "workpaper",
    "wrkpaper": "workpaper", "wps": "workpapers", "exp": "expenses", "exps": "expenses", "tr": "trade receivables",
    "ar": "trade receivables", "tp": "trade payables", "ap": "trade payables", "far": "fixed asset register",
    "fa": "fixed assets", "brs": "bank reconciliation", "reco": "reconciliation", "recon": "reconciliation",
    "reconcilation": "reconciliation", "tb": "trial balance", "bs": "balance sheet", "pl": "profit and loss",
    "p&l": "profit and loss", "gl": "general ledger", "pls": "please", "plz": "please", "pl0x": "please",
    "u": "you", "ur": "your", "thx": "thanks", "thnx": "thanks", "thnks": "thanks", "tq": "thanks", "ty": "thanks",
    "wrt": "with respect to", "mak": "make", "mke": "make", "aging": "ageing", "ageing": "ageing", "w.r.t": "with respect to", "amt": "amount", "bal": "balance", "dr": "debit", "cr": "credit",
}
HINGLISH = [  # phrases first, so "bana do" is read before "do"
    (r"\bek\s+baar\s+(?:aur|fir|phir)\b", "again"), (r"\b(?:phir|fir)\s+se\b", "again"), (r"\bdobara\b", "again"),
    (r"\b(?:bana|kar|de|nikal|dhund|dikha|check\s+kar)\s*(?:do|dijiye|dena|o)\b", "make"),
    (r"\bready\s+kar(?:o|do)?\b", "make"), (r"\b(?:banao|karo|nikalo|dhundo|dhundho|dikhao|chahiye|bhejo)\b", "make"),
    (r"\bbhi\b", "also"), (r"\b(?:galti|galtiyan|galtiya|gadbad|gadbadi)\b", "errors"), (r"\bfarak\b", "difference"),
    (r"\b(?:isme|ismein|is\s+file\s+(?:me|mein)|ye\s+file|yeh\s+file)\b", "this file"),
    (r"\b(?:is|ye|yeh|iss)\s+(?=(?:file|sheet|data|schedule|listing|register|ledger|workbook)\b)", "this "),
    (r"\b(?:kya|kitna|kitne|kaun|kaunsa|kaise|kyun|kyu|kab)\b", "?q"),
    (r"\b(?:dhanyavad|dhanyawad|shukriya)\b", "thanks"), (r"\b(?:theek|thik)\s+hai\b", "ok"), (r"\baccha\b", "ok"),
]


def _distance(a: str, b: str, limit: int) -> int:
    """Edits between two words (a swap of neighbours counts as one), stopping once past ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous2, previous = None, list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            current[j] = min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            if previous2 is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                current[j] = min(current[j], previous2[j - 2] + 1)
        if min(current) > limit:
            return limit + 1
        previous2, previous = previous, current
    return previous[-1]


# Everyday words one letter away from an audit word ("fine"/"find", "best"/"test"), never corrected.
PLAIN = set("fine best lost post more nice good done then than that them they this with what have from your yours "
            "when were where wise west vest cost most must just made mode same some sale sell mail main file data "
            "date list lists last least tell talk take sent shown show also only once over under note notes nett "
            "full fill rest each such both much many test kind hold told cold sold bold well will tall ball".split())


def correct(word: str) -> str:
    """A misspelt word of the audit vocabulary put right, when exactly one word is closest."""
    if len(word) < 4 or word in VOCABULARY or word in PLAIN or not word.isalpha():
        return word
    limit = 1 if len(word) <= 6 else 2
    scored = [(d, v) for v in VOCABULARY if abs(len(v) - len(word)) <= limit for d in [_distance(word, v, limit)] if d <= limit]
    if not scored:
        return word
    best = min(d for d, _ in scored)
    winners = {v for d, v in scored if d == best}
    return winners.pop() if len(winners) == 1 else word


def normalise(text: str) -> str:
    out = " ".join(str(text or "").casefold().replace("&", " and ").split())
    out = out.replace("p and l", "profit and loss")
    for pattern, plain in HINGLISH:
        out = re.sub(pattern, plain, out)
    words = []
    for token in re.findall(r"\?q|[a-z0-9][a-z0-9.&/'-]*|\?", out):
        token = token.strip(".'")
        words.append(SHORT_FORMS.get(token, correct(token)))
    return " ".join(words).replace(" ?", "?")


# --------------------------------------------------------------------------- reading the request

ACKNOWLEDGE = set("thanks thank you ok okay k cool great nice perfect good fine done got it that's thats looks all a "
                  "lot so much very awesome super alright right sure noted understood wow superb excellent with this that it "
                  "is was work works worked now".split())
_QUESTION_START = re.compile(r"^(?:\?q\b|what|how|which|who|whom|whose|when|where|why|is|are|was|were|does|did|do\s+i|"
                             r"should|shall\s+i|can\s+i|could\s+i|may\s+i|tell\s+me|explain|any\s+idea|(?:can|could|would)\s+you\s+(?:please\s+)?(?:tell|explain|say))\b")
_ASKS_ASSISTANT = re.compile(r"^(?:please\s+)?(?:can|could|would|will)\s+(?:you|u)\s+(?:please\s+|kindly\s+|pls\s+)?(?:" +
                             "|".join(VERBS) + r"|do|redo|again)\b")
_VERB = re.compile(r"\b(?:" + "|".join(VERBS) + r"|do|make|want|need|again)\b")
_NOUN = re.compile(r"\b(?:" + "|".join(NOUNS) + r"|wise|bucket|buckets|lead\s+schedule|lead\s+sheet|working\s+papers?|"
                   r"audit\s+(?:work|file|procedures?|checks?|programme|program))\b")
_STRICT = re.compile(r"\bworkpapers?\b|\bworking\s+papers?\b|\bworkings?\b|\blead\s+(?:schedule|sheet)\b|"
                     r"\baudit\s+(?:work|file|procedures?|checks?|programme|program)\b")
_AREA = re.compile(r"\b(?:" + "|".join(AREAS) + r"|property\s+plant|related\s+part(?:y|ies)|employee\s+benefits?|"
                   r"cost\s+of\s+(?:sales|goods)|balance\s+sheet|cash\s+flow|other\s+income)\b")
_FAULT = re.compile(r"\b(?:errors?|discrepanc\w*|mistakes?|exceptions?|issues?|anomal\w*|differences?|mismatch\w*|wrong|"
                    r"incorrect|problems?)\b")
_DATA = re.compile(r"\b(?:listing|list|schedule|register|sheet|workbook|file|data|statement|ledger|book|report|working|excel)\b")
_FOLLOW = re.compile(r"\b(?:again|redo|rerun|repeat|once\s+more|try\s+again|same|too|also|as\s+well|instead|next|"
                     r"now\s+(?:for\s+)?\w+)\b|^and\s+\w+")
_BANK = re.compile(r"\bbank\s+reconciliation|\bbank\s+(?:book|statement)|\bcash\s*book\b|\bpassbook\b")
# Verbs that ask for work to be produced, as against reading what is there ("summarise this statement", "list the
# columns", "show me the file"): only these make a request work with a noun alone and no area named.
_MAKING = re.compile(r"\b(?:give|make|prepare|create|draft|build|generate|provide|produce|redo|rerun|recompute|"
                     r"recalculate|reperform|tabulate|split)\b")
_FORMATS = re.compile(r"\b(?:word|docx|doc|pdf|ppt|pptx|powerpoint|slides?|deck|presentation)\b")
_EXCEL = re.compile(r"\b(?:excel|xlsx|xls|csv|spreadsheet|worksheet|(?<!balance )sheet)\b")  # "balance sheet" is a statement


@dataclass
class Reading:
    text: str                       # the message in plain words
    kind: str                       # "acknowledge", "question", "work", "follow_up" or "other"
    names_area: bool = False
    names_data: bool = False
    has_verb: bool = False
    faults: bool = False
    bank: bool = False
    formats_only: list[str] = field(default_factory=list)  # only Word / PDF / PowerPoint asked for


def read(message: str, data_words: set[str] | frozenset[str] = frozenset(), previous_work: bool = False) -> Reading:
    """The kind of request a message makes; ``data_words`` are telling words of the attached files' names."""
    text = normalise(message)
    words = re.findall(r"[a-z0-9']+", text)
    named_data = bool(set(w for w in words if len(w) >= 2) & set(data_words)) or bool(re.search(r"\bthis\s+file\b", text))
    # "bank statement", "bank book": a document, not the bank balances area
    area_text = re.sub(r"\bbank\s+(?:statements?|books?|passbooks?)\b", " ", text)
    r = Reading(text, "other", bool(_AREA.search(area_text)), named_data, bool(_VERB.search(text)), bool(_FAULT.search(text)),
                bool(_BANK.search(text) or re.search(r"\breconcil\w*\b.*\bbank\b|\bbank\b.*\breconcil", text)))
    formats = set(_FORMATS.findall(text))
    if formats and not _EXCEL.search(text):
        r.formats_only = sorted(formats)
    if words and len(words) <= 6 and all(w in ACKNOWLEDGE for w in words):
        r.kind = "acknowledge"
        return r
    subject = r.names_area or r.names_data or bool(_DATA.search(text))
    question = bool(_QUESTION_START.search(text) or text.rstrip().endswith("?")) and not _ASKS_ASSISTANT.search(text)
    if question and previous_work and r.names_area and re.match(r"^(?:and|what\s+about|how\s+about|now|same\s+for)\b", text):
        r.kind = "follow_up"  # "and debtors?", "what about creditors?" after a workpaper: the same work for them
        return r
    if question:
        # "is there any mistake in the prepaid schedule?" asks for the checks to be done
        # ... but "were there any errors?" asks about work already done
        r.kind = "work" if r.faults and subject and not re.match(r"^(?:\?q\s+)?(?:what|why|how|was|were|did)\b", text) else "question"
        return r
    reading_only = not r.names_area and not r.faults and not _STRICT.search(text) and not _MAKING.search(text) and \
        bool(re.search(r"\b(?:summari[sz]e|list|show|extract|describe|explain|read|tell|display|view|open)\b", text))
    if reading_only:
        r.kind = "question"  # "summarise this bank statement", "extract the columns": the document is read, not worked
    elif _STRICT.search(text) or (_MAKING.search(text) and _NOUN.search(text)) or (subject and (r.has_verb or _NOUN.search(text) or r.faults)) or (r.faults and _DATA.search(text)):
        r.kind = "work"
    elif previous_work and _FOLLOW.search(text):
        r.kind = "follow_up"
    return r
