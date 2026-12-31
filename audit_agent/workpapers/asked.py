"""What a message asks for, part by part, so that a reply can be held to it.

"Check PF, ESI and net pay" is three pieces of work. Each engine says which pieces it really carried out (``Procedure.covers``
and the ``performed`` argument of the assistant); a reply may call itself completed only when every piece asked for is among
them. The topics are the common pieces of audit work, by what they are, never by the name of a client, file or account.

Standard library only: it is copied into the sandbox next to procedures.py.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_NOT = r"(?:\bnot\b|n'?t\b|\bun-?|\bnahi\w*|\bnahin\b)"
_WRONG = r"(?:wrong|incorrect|error|mistake|galat|differ\w*|mismatch\w*)"
_CHECKING = re.compile(
    r"\b(?:check\w*|chk|verif\w*|vouch\w*|test\w*|re-?comput\w*|re-?calculat\w*|re-?perform\w*|comput\w*|calculat\w*|work\s+out|audit\w*|"
    r"review\w*|examin\w*|validat\w*|confirm\w*|wrong|incorrect|correct\w*|right|errors?|mistakes?|galat|sahi|jaanch\w*|janch\w*|dekho|"
    r"as\s+per|schedule\s+(?:ii|2)|how\s+much)\b", re.I)


@dataclass(frozen=True)
class Topic:
    key: str
    label: str              # how it is named when it is still missing
    pattern: re.Pattern
    when: re.Pattern | None = None   # only when the message also says this


def _t(key: str, label: str, pattern: str, when: str | re.Pattern | None = None) -> Topic:
    return Topic(key, label, re.compile(pattern, re.I | re.S), re.compile(when, re.I | re.S) if isinstance(when, str) else when)


_INVOICE = r"\b(?:invoice|bill|receipt|challan|voucher)\b"
RATIOS = {
    "current ratio": r"\bcurrent\s+ratios?\b|\bliquidity\b[^.?!]{0,30}\bratios?\b",
    "quick ratio": r"\b(?:quick|acid[\s-]*test|liquid)\s+ratios?\b|\bliquidity\b[^.?!]{0,30}\bratios?\b",
    "debt-equity ratio": r"\bdebt\s*(?:to|[-/:])?\s*equity\b|\bd/e\s+ratio\b",
    "net profit margin": r"\bnet\s+(?:profit\s+)?margins?\b|\bnet\s+profit\s+(?:ratio|percentage|%)|\bnp\s+(?:ratio|margin)\b|\bprofitability\b[^.?!]{0,30}\bratios?\b",
    "gross profit margin": r"\bgross\s+(?:profit\s+)?margins?\b|\bgross\s+profit\s+(?:ratio|percentage|%)|\bgp\s+(?:ratio|margin)\b",
    "interest cover": r"\binterest\s+(?:cover(?:age)?|service)\b",
    "return on equity": r"\breturn\s+on\s+(?:equity|net\s*worth)\b|\broe\b",
}

# The message is about reading one bill ("who issued it, dated when, how much in total?"), not about a register of them.
_ONE_BILL = r"\b(?:invoice|bill|receipt|challan)\b(?!s)(?=.*\b(?:who|what|when|how|read|scan\w*|extract|kaun|kya|kab|kitn[ai]|batao)\b)|\b(?:who|what|when|how|read|scan\w*|extract|kaun|kya|kab|kitn[ai])\b.*\b(?:invoice|bill|receipt|challan)\b(?!s)"

TOPICS: list[Topic] = [
    _t("tally", "whether the debits and credits agree",
       r"\btall(?:y|ies|ied|ying)\b|\bdebits?\b.{0,20}\bcredits?\b.{0,25}\b(?:barabar|equal\w*|same|match\w*|agree\w*)\b|\bdebits?\b.{0,25}\b(?:equals?|agrees?|match\w*)\b.{0,15}\bcredits?\b|"
       r"\b(?:trial\s+balance|tb)\b.{0,25}\b(?:balances?(?!\s*sheet)|agrees?|match\w*|balanced)\b|\b(?:in|out\s+of)\s+balance\b"),
    _t("wrong_side", "accounts that look wrong or are on the wrong side",
       r"\b(?:wrong|opposite|incorrect|galat|other|ulta|ulti)\s+sides?\b|\bbalances?\b[^.?!]{0,15}\bult[aie]\b|\b(?:abnormal|unusual|contrary|adverse)\s+balances?\b|\b(?:odd|strange|unusual|abnormal|suspicious)\b[^.?!]{0,25}\b(?:balances?|accounts?|ledgers?)\b|"
       r"\b(?:accounts?|ledgers?|balances?|heads?)\b.{0,30}\b(?:looks?|seems?|appears?|are|is)\s+(?:to\s+be\s+)?(?:wrong|odd|unusual|abnormal|incorrect|galat)\b|"
       r"\bdebit\s+balances?\s+(?:in|of|under)\s+(?:the\s+)?(?:creditors?|payables?|liabilit\w+|income)|"
       r"\bcredit\s+balances?\s+(?:in|of|under)\s+(?:the\s+)?(?:debtors?|receivables?|assets?|expenses?)"),
    _t("totals", "the totals added up again",
       r"\b(?:check|verify|recheck|test|confirm|re-?add|cast|foot|tick)\w*\b[^.?!]{0,40}\b(?:sub-?)?totals?\b|\b(?:re-?)?cast(?:s|ing)\b|"
       r"\b(?:sub-?)?totals?\b[^.?!]{0,25}\b(?:are|is|add\w*\s+up|adding|cast)\b[^.?!]{0,20}(?:\b(?:right|correct|ok|wrong|sahi|up)\b)|"
       r"\bbalance\s+sheet\b[^.?!]{0,25}\b(?:balances?|agrees?|tall(?:y|ies)|match\w*)\b|\b(?:are|is|do|does|whether)\b[^.?!]{0,25}\b(?:sub-?)?totals?\b[^.?!]{0,45}\b(?:right|correct\w*|ok|okay|wrong|accurate|sahi|galat)\b|"
       r"^\W*(?:(?:please|pls|kindly|can\s+you)\s+)*(?:foot|cast)\b|\b(?:foot|cast)\s+(?:the|this|these|all|and\s+cast|and\s+foot)\b|\badd(?:s|ed|ing)?\s+up\b|\btotal\w*\s+sahi\b"),
    *[_t(f"ratio:{name}", f"the {name}", pattern) for name, pattern in RATIOS.items()],
    _t("bank_reconciliation", "the reconciliation of the bank statement with the books",
       r"\breconcil\w*|\breco\b|\bbank\b[^.?!]{0,40}\b(?:differ\w*|mismatch\w*|not\s+(?:agree|match|tally))\b|\b(?:differ\w*|mismatch\w*)\b[^.?!]{0,30}\bbank\b|\bbrs\b|\bmilan\b|\bmila(?:o|na|\s+do|\s+ke)\b",
       r"\bbank\b|\bcash\s*book\b|\bpass\s*book\b|\bbrs\b"),
    _t("unmatched", "the list of items that do not match",
       rf"\b(?:items?|entr(?:y|ies)|transactions?|cheques?|lines?|amounts?|rows?|which|what)\b[^.?!;,]{{0,40}}{_NOT}\s*-?(?:\w+\s+)?(?:match\w*|reconcil\w*|"
       r"tall\w*|agree\w*|clear\w*|present\w*|found)|\bun-?(?:matched|reconciled|cleared|presented)\b|\bmatch\s+nahi\w*|\bmismatch\w*|"
       r"\boutstanding\s+(?:cheques?|items?|entries)|\bdifferences?\s+(?:list|between)",
       r"\breconcil\w*|\breco\b|\bbrs\b|\bbank\b|\bmatch\w*|\bbooks?\b"),
    _t("paid_twice", "bills paid twice",
       r"\b(?:paid|pay(?:ments?|ing)?|book(?:ed|ing)|record(?:ed)?|bills?|invoices?|vouchers?)\b[^.?!]{0,40}\b(?:twice|two\s+times|double|more\s+than\s+once|"
       r"do\s+ba+r|dobara|do\s+dafa|repeated(?:ly)?|again)\b|\b(?:duplicat\w+|double|repeat(?:ed)?)\s+(?:payments?|bills?|invoices?|paid|vouchers?)\b|"
       r"\b(?:payments?|bills?|invoices?)\s+duplicat\w+"),
    _t("cash_limit", "cash payments over the section 40A(3) limit",
       r"\b40\s*-?\s*a\s*\(?\s*3\b|\bcash\s+(?:me\w?\s+)?(?:payments?|expenses?|expenditure|paid|vouchers?|purchases?)\b[^.?!]{0,45}(?:\b(?:above|over|more\s+than|"
       r"exceed\w*|greater|beyond|crossing|upar|zyada|limit)\b|>)"),
    _t("depreciation", "the depreciation worked out again", r"\bdepreciation\b|\bdep(?:n|rn|rec|r)\b\.?|\bdepreciat\w+", _CHECKING),
    _t("pf", "provident fund (PF)", r"\be?pf\b|\bprovident\s+fund\b", _CHECKING),
    _t("esi", "employees' state insurance (ESI)", r"\besi[cs]?\b|\bstate\s+insurance\b", _CHECKING),
    _t("tds", "tax deducted at source (TDS)", r"\btds\b|\btax\s+deduct(?:ed|ion)\s+at\s+source\b", _CHECKING),
    _t("prof_tax", "professional tax", r"\bprof(?:essional|ession|\.)?\s+tax\b|\bp\.?\s?tax\b", _CHECKING),
    _t("net_pay", "net pay", r"\bnet\s+(?:pay|salar\w+|payable|wages?)\b|\btake\s*-?\s*home\b|\bin\s*-?hand\b", _CHECKING),
    _t("credit_available", "how much input tax credit can be taken",
       r"\b(?:how\s+much|eligible|available|claim\w*|take|avail\w*|allowed|total|kitna)\b[^.?!]{0,40}\b(?:itc|input\s+(?:tax\s+)?credit|gst\s+credit)\b|"
       r"\b(?:itc|input\s+(?:tax\s+)?credit|gst\s+credit)\b[^.?!]{0,40}\b(?:take|claim\w*|availab\w+|eligib\w+|avail|can|milega|allowed)\b"),
    _t("credit_blocked", "the invoices whose credit cannot be taken",
       rf"\b(?:invoices?|bills?|itc|credit|suppliers?)\b[^.?!]{{0,40}}(?:{_NOT}\s*(?:(?:be|we|i|they|you|the\s+client)\s+){{0,2}}(?:eligible|allowed|available|claim\w*|taken?|get)|\bineligible\b|\bblocked\b|\bdisallow\w*)|"
       r"\b(?:ineligible|blocked)\s+(?:itc|credit|invoices?|input)|\b17\s*\(\s*5\s*\)", r"\b(?:itc|credit|gst\w*|2b|3b)\b"),
    _t("tax_rate", "the tax checked against the rate on each invoice",
       r"\b(?:tax|gst|igst|cgst)\b[^.?!]{0,40}\b(?:match\w*|agree\w*|correct\w*|as\s+per|against|according|right|sahi)\b[^.?!]{0,30}\brates?\b|"
       r"\brates?\b[^.?!]{0,40}\b(?:tax|gst)\b[^.?!]{0,30}\b(?:match\w*|agree\w*|correct\w*|right|sahi)\b|\b(?:tax|gst)\s+rates?\b[^.?!]{0,30}\b(?:check\w*|correct\w*|wrong|right|match\w*|agree\w*|sahi|galat)\b"),
    _t("invoice_arithmetic", "whether the tax and the total are calculated correctly",
       r"\b(?:gst|tax)\b[^.?!]{0,25}\b(?:charged|levied|applied)\b[^.?!]{0,15}\b(?:correct\w*|right\w*|properly|wrong\w*|sahi)\b|\b(?:gst|tax|total|amount|figures?)\b[^.?!]{0,40}\b(?:calculat\w+|comput\w+|worked\s+out|add\w*\s+up)\b[^.?!]{0,20}\b(?:correct\w*|right\w*|properly|sahi|wrong\w*)|"
       r"\b(?:check|verify|recheck|re-?calculat\w*|re-?comput\w*)\b[^.?!]{0,30}\b(?:gst|tax|calculations?|arithmetic|maths?)\b|"
       r"\b(?:gst|tax|total|calculations?|arithmetic)\s+(?:is|are)?\s*(?:correct|right|sahi)\b|\b(?:is|are)\s+the\s+(?:gst|tax|total)[^.?!]{0,20}\b(?:correct|right)\b",
       _INVOICE),
    _t("supplier", "the supplier", r"\b(?:supplier|vendor|seller|issued\s+by|kis\s?ka|kisne|whose)\b|\bwho\s+(?:has\s+)?(?:issued|raised|sent|billed|made)\b|\bfrom\s+whom\b", _INVOICE + r"(?!s)(?=.*\b(?:who|what|read|scan\w*|extract|supplier\s+name|details?|kaun|kis\s?ka|kisne|naam|batao)\b)|"
       r"\b(?:who|read|scan\w*|extract|kaun|kis\s?ka|kisne|naam)\b.*" + _INVOICE),
    _t("document_number", "the invoice number", r"\b(?:invoice|bill|document|receipt)\s*(?:ka\s+)?(?:no|num(?:ber)?|#)\b", r"\b(?:who|what|read|scan\w*|extract|give|tell|find|kya|kaun|batao)\b"),
    _t("document_date", "the invoice date", r"\bdated\s+(?:when|what|kab)\b|\bwhen\b[^.?!,]{0,20}\b(?:issued|dated|raised|made)\b|\bdate\s+of\s+(?:the\s+|this\s+)?(?:invoice|bill|document|receipt)\b|\bkab\s+ka\b", _ONE_BILL),
    _t("document_date", "the invoice date", r"\b(?:invoice|bill|document|receipt)\b[^.?!]{0,25}\bdate\b", r"\b(?:who|what|read|scan\w*|extract|give|tell|kya|kaun|batao)\b"),
    _t("document_total", "the invoice total", r"\bhow\s+much\b[^.?!,]{0,20}\b(?:total|all|payable|due|for)\b|\bhow\s+much\s+is\s+(?:it|the\s+bill)\b|\b(?:grand\s+total|total\s+(?:amount|value|payable))\b|\bkitn[ei]\s+ka\b", _ONE_BILL),
    _t("document_total", "the invoice total", r"\b(?:invoice|bill|document|receipt)\b[^.?!]{0,35}\b(?:total|amount)\b", r"\b(?:who|what|read|scan\w*|extract|give|tell|kitna|kitni|batao)\b"),
    _t("key_terms", "the key terms", r"\b(?:key|main|important|principal|salient)\s+(?:terms?|points?|clauses?|conditions?)\b"),
    _t("covenants", "the financial covenants", r"\bcovenants?\b|\bratios?\b[^.?!]{0,30}\b(?:maintain\w*|kept|keep|comply|required|breach\w*)\b|\b(?:maintain\w*|keep|comply|required|breach\w*)\b[^.?!]{0,30}\bratios?\b"),
    _t("on_default", "what happens on default", r"\bdefaults?\b", r"\b(?:loan|agreement|sanction|facility|borrow\w*|lender|contract|deed|lease|document)\b"),
    _t("inconsistencies", "anything that is inconsistent",
       r"\b(?:inconsisten\w+|contradict\w+|conflict\w*|discrepanc\w+)\b|\bdo(?:es)?\s+not\s+agree\s+(?:with|within|between)\b",
       r"\b(?:agreement|sanction|deed|contract|document|letter|policy|minutes|lease|loan|facility)\b"),
    _t("contents", "what the files are",
       r"\bwhat(?:'?s|\s+is|\s+are|\s+all)?\s+(?:is\s+)?(?:there\s+)?(?:in|inside)\s+(?:it|this|here|these|the\s+(?:zip|pack\w*|folder|files?|archive|bundle|e-?mail|mail|deck|presentation))\b|"
       r"\b(?:what|which|kaun\s?(?:se|si|sa)?|kitni|kitne|how\s+many)\s+(?:all\s+)?(?:files|documents|papers|sheets)\b[^.?!]{0,25}\b(?:in|inside|isme\w?|is\s+(?:zip|folder|pack|e-?mail|mail)|here|hai|hain)\b|"
       r"\bkya\s+kya\s+h(?:ai|e|ain)\b[^.?!]{0,20}\b(?:is\w*|zip|folder|pack|file|e-?mail|mail)\b|\bcontents?\s+of\s+(?:the|this)\s+(?:zip|pack\w*|folder|archive|bundle|e-?mail|mail|deck|presentation)|\b(?:list|name)\s+(?:all\s+)?(?:the\s+)?(?:files|documents)\s+(?:in|inside)\b|"
       r"\b(?:is|isme|isme\w?)\s+(?:me\w?\s+)?kya\s+(?:kya\s+)?h(?:ai|e)\b"),
    _t("cut_off", "cut-off (entries outside the period)", r"\bcut[\s-]*off\b|\b(?:outside|after|before)\s+(?:the\s+)?(?:year|period)(?:[\s-]*end)?\b", _CHECKING),
    _t("missing_numbers", "missing numbers in the sequence",
       r"\b(?:missing|gaps?|break\w*|skipped)\b[^.?!]{0,25}\b(?:numbers?|nos?|sequence|serial|series|vouchers?|invoices?|cheques?)\b|\bsequence\b[^.?!]{0,20}\b(?:check|gap|missing|break)"),
    _t("negative_balances", "negative balances", r"\bnegative\s+(?:balances?|amounts?|figures?|stock|quantit\w+)\b"),
]
BY_KEY = {t.key: t for t in TOPICS}

# "Do not check PF", "no need for a reconciliation": named, but not asked for. "Items that do not match" is asked for.
_DECLINED = re.compile(r"(?:\b(?:do\s*n[o']?t|don'?t|never|no\s+need\s+(?:to|for|of)|without|skip|ignore|except|leave\s+out|not\s+asking\s+(?:for|to))\s+"
                       r"(?:(?:do|make|check|prepare|run|perform|include|need|want|the|a|any|this|me|to|bank)\s+){0,4})$", re.I)
_LABEL_WORDS = re.compile(r"[^a-z0-9]+")


def parts(request: str) -> list[Topic]:
    """The pieces of audit work a message asks for, in the order it names them."""
    text = " ".join((request or "").split())
    found: list[tuple[int, Topic]] = []
    for topic in TOPICS:
        if topic.when is not None and not topic.when.search(text):
            continue
        for m in topic.pattern.finditer(text):
            if _DECLINED.search(text[:m.start()]):
                continue
            found.append((m.start(), topic))
            break
    out: dict[str, Topic] = {}
    for _, topic in sorted(found, key=lambda x: x[0]):
        out.setdefault(topic.key, topic)
    return list(out.values())


def keys(request: str) -> list[str]:
    return [t.key for t in parts(request)]


def label(key: str) -> str:
    return BY_KEY[key].label if key in BY_KEY else key.replace("_", " ")


_CLAUSE = re.compile(r"(?<!\brs)(?<!\bno)[.;?!\n]+(?!\d)|,?\s+(?:\band\b|\baur\b|\bthen\b|\balso\b)\s+(?:also\s+)?(?=(?:check|verify|find|list|tell|give|show|identify|compare|compute|calculate|"
                     r"recompute|recalculate|test|confirm|explain|summar\w*|prepare|make|draft|create|review|analy[sz]e|reconcile|whether|which|how|what|is|are|does|do)\b)", re.I)
_WORK = re.compile(r"\b(?:check|verify|find|identify|compare|re-?comput\w*|re-?calculat\w*|calculat\w*|comput\w*|work\s+out|test|confirm|review|analy[sz]e|prepare|make|draft|create|"
                   r"reconcile|explain|summar\w*|whether|which|how\s+(?:much|many)|does|are\s+there|is\s+there|any|banao|nikalo|batao|dekho)\b", re.I)
# Words that carry no subject of their own: a clause made of them only speaks of what the rest of the message names.
_PLAIN = frozenset("""a an the this that these those it its they them their there here my our your his her we you me us i he she one ones each every all any some both no not
of in on at to for from by with within against as per than and or but if so then also too only just please pls kindly can could would should shall will may must do does did done is are was were be been
being have has had what which who whom whose where when why how much many more most less about into out up down over under above below between
check verify find identify compare compute calculate recompute recalculate work test confirm review go through look tell give show list name explain summarise summarize describe prepare make draft create
analyse analyze see let know help want need read say state mention note report
wrong right correct incorrect error mistake difference different amount figure number total value result answer item entry detail reason matter issue exception problem case row line column
export download extract file sheet register workbook excel document attached given client audit auditor book data record listing schedule statement paper working workpaper wp team
year month period date current previous last first new old same other rule law act section rs inr rupee rupees lakh crore
karo kar karke do hai hain kya aur ya ki ka ke ko me mein se par pe jo bhi batao dekho sab nikalo dikhao chahiye galat sahi kitna kitni kaun kaunsa kis wala wale wali banao mera iska isme ye yeh usme""".split())


# "Which ones are wrong?" leans on what was named before it; as the first thing asked it is a question of its own.
_ASKS = re.compile(r"^(?:and|also|then|aur|plus|please|pls|kindly|ok|so|but|-|\s)*(?:who|whom|whose|what|when|where|why|which|how|are|is|was|were|do|does|did|has|have|can|could|should|will|need|want|give|show|list|tell|"
                   r"kya|kaun\w*|kitn[aei]|kab|kis\w*)\b", re.I)
_QUESTION = re.compile(r"^(?:and|also|then|aur|plus|ok|so|but|-|\s)*(?:does|do|did|is|are|was|were|has|have|why|which|how|kya|kaun\w*)\b(?!\s+you\b)", re.I)
_WHO_WHEN = re.compile(r"^(?:and|also|then|aur|plus|please|pls|kindly|ok|so|but|-|\s)*(?:who|whom|when|kisne|kab)\b", re.I)  # a person or a date: never answered by a check of figures
_JUDGES = re.compile(r"\b(?:totals?|amounts?|figures?|numbers?|values?|results?|differences?|right|wrong|correct|incorrect|errors?|mistakes?|sahi|galat|barabar|equal)\b", re.I)
_FRAGMENT = re.compile(r"[,;]\s+(?:and|aur|plus)\s+|\s+[-–—]\s+|[,;:]\s+(?=(?:who|whom|whose|what|when|where|why|which|how|are|is|does|do|did|dated|kya|kaun|kitn[aei]|kab)\b)", re.I)


def _stem(word: str) -> str:
    return re.sub(r"e+$", "", re.sub(r"(?:ies|es|s|ing|ed)$", "", word)) if len(word) > 4 else word


# Words that name records and the things listed in them: said to point at the data, not to ask for one more piece of work.
_SOURCES = frozenset("""employee staff worker director asset party person account ledger general bank cash book passbook balance trial tb profit loss sheet register salary payroll wage muster roll
invoice bill voucher cheque purchase sale expense income debit credit agreement deed letter loan sanction document file folder zip pack email mail deck slides presentation scan scanned pdf image photo excel word csv export download
gstr gst 2b 3b 2a machinery plant equipment vehicle car computer laptop furniture fixture building land office general client company companies ltd limited pvt private india indian rule slab
fixed slm wdv straight line written down method residual useful life deduct deducted kata kaata kati kaati kate katna properly cy py fy ay both same each per annum percent audit financial finance statement accounts accounting
january february march april may june july august september october november december jan feb mar apr jun jul aug sep oct nov dec""".split())
_PLAIN_STEMS = frozenset(_stem(w) for w in _PLAIN | _SOURCES) | _PLAIN | _SOURCES
_PAIRS = re.compile(r"\b(plant|furniture|land|debits?|profit|terms|cash|goods|income|receipts?|assets?|equity|property|loans?|salar(?:y|ies)|date|name|first)\s+(?:and|&)\s+"
                    r"(machinery|equipment|fixtures?|fittings?|buildings?|credits?|loss|conditions|bank|services?|expenditure|expenses?|payments?|liabilit(?:y|ies)|plant|advances?|wages|last)\b", re.I)


def _items_left(part: str, patterns: list[re.Pattern]) -> list[tuple[str, set[str]]]:
    """Members of a list that no piece covers: the gratuity in "check PF, ESI and gratuity"."""
    text = _PAIRS.sub(r"\1  \2", re.sub(r"\([^)]*\)", lambda m: " " * len(m.group()), part))
    covered = [m.span() for p in patterns for m in p.finditer(text)]
    out, at = [], 0
    pieces = re.split(r"(,\s+(?:and\s+|aur\s+|or\s+)?|\s+(?:and|aur|plus|&)\s+)", text)
    if len(pieces) < 3:
        return []
    for n, piece in enumerate(pieces):
        begin, at = at, at + len(piece)
        if n % 2 or any(a < at and b > begin for a, b in covered):
            continue
        if words := {_stem(w) for w in re.findall(r"[a-z]{2,}", piece.casefold())} - _PLAIN_STEMS:
            out.append((" ".join(piece.split()), words))
    return out


def unrecognised(request: str, known: str = "") -> list[str]:
    """Clauses that ask for work none of the topics describes; nothing in the program can vouch that it was done.

    ``known`` holds words that name the data itself (the titles of the listings), which are not work of their own.
    """
    topics = parts(request)
    # every pattern of a piece counts, also one that was not the first to match
    patterns = [t.pattern for t in TOPICS if t.key in {x.key for x in topics}]
    named = False
    said, other = set(_stem(w) for w in re.findall(r"[a-z]{2,}", known.casefold())), []
    for clause in _CLAUSE.split(request or ""):
        working = False
        for part in _FRAGMENT.split(clause or ""):  # "list the wrong invoices, and vendors with no GSTIN"
            part = " ".join(part.split()).strip(" ,:-")
            words = {_stem(w) for w in re.findall(r"[a-z]{2,}", part.casefold())}
            asks = bool(_ASKS.search(part))
            working = working or asks or bool(_WORK.search(part))
            if any(p.search(part) for p in patterns):
                left = _items_left(part, patterns)
                said |= words - {w for _, extra in left for w in extra}
                other += [(piece, extra, True, False) for piece, extra in left]
                working = named = True
            elif part:
                other.append((part, words, working, asks and not named and bool(_JUDGES.search(part) or _QUESTION.search(part)) or bool(_WHO_WHEN.search(part))))
    return [part for part, words, working, alone in other if alone or working and words - said - _PLAIN_STEMS]
