"""Any request, in any words, becomes a plan the program can check.

The local model reads the message and what the files look like (sheet names, headings, five sample rows) and fills in a form:
what is wanted, each thing that was asked for in the user's own words, which of the program's procedures do it, which tables
have to be made with which columns, and how they should look. The form is held to a schema while the model writes it, and
``check`` then holds it to the files: a table or a column that does not exist, a colour nobody knows or a wish that was left out
goes back to the model once. What still does not fit is dropped and said, never guessed.

The model works nothing out here and no figure of the client passes through the plan: the figures come from Python later on.
"""

from __future__ import annotations

import copy
import json
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from difflib import get_close_matches
from typing import Any, Callable, Sequence

import pandas as pd

from audit_agent.genesis import amounts, blanks, checker, groups, intent, knowledge, recount, removal, rules, when, wording
from audit_agent.genesis.evidence import Evidence, Frame, _show, idkey, says_no
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, Outline, Reply
from audit_agent.workpapers import corrections
from audit_agent.workpapers.corrections import Look

SAMPLE = 5                 # rows of a table the model sees
WIDEST = 24                # columns of a table that are shown with sample values
OUTLINE_CHARS = 5200       # about 1,900 tokens; the 7B model reads that in a few seconds
SAME_SHEETS = 2            # this many sheets with the same headings are offered as one table as well

# What the program can already do by itself, each for exactly what it says. ``ask`` is the plain request the procedure is given.
PROCEDURES: dict[str, tuple[str, str]] = {
    "full_review": ("a complete audit of all the files: every check that applies, a whole set of working papers", "Check everything and prepare the audit workpapers"),
    "analytical_review": ("compare financial statements with last year: movements, ratios, unusual changes", "Analyse the financial statements: variance, ratios and unusual movements"),
    "bank_reconciliation": ("match the single entries of a bank statement with the single entries of the cash or bank book", "Reconcile the bank statement with the books and list the items that do not match"),
    "depreciation": ("work the depreciation of a fixed asset register out again", "Check the depreciation"),
    "payroll": ("test PF, ESI, professional tax and net pay in a payroll sheet", "Check PF, ESI, professional tax and net pay"),
    "gst": ("test input tax credit in GSTR-2B or a purchase register", "Which invoices have blocked credit, and how much input tax credit can be taken?"),
    "trial_balance": ("test whether a trial balance tallies and which accounts stand on the wrong side", "Does the trial balance tally? List the accounts on the wrong side"),
    "paid_twice": ("find bills or payments entered twice in a ledger", "Find bills paid twice"),
    "cash_limit": ("find cash payments over the section 40A(3) limit", "Find cash payments over the section 40A(3) limit"),
    "cut_off": ("find entries dated outside the period", "Check cut-off"),
    "loan_review": ("read a loan agreement: key terms, covenants, default", "Review the loan agreement: key terms, covenants, what happens on default and anything inconsistent"),
    "rules_test": ("test the records of a table against the written conditions of an attached agreement or policy", ""),
    "read_documents": ("answer from the text of an attached document (agreement, letter, PDF)", ""),
    "explain": ("explain a rule or an idea of accounting, tax or audit in words; nothing is made from the tables", ""),
}

PARTS = ("header", "title", "totals", "figures", "text", "row", "column", "tab", "sheet", "flagged")
DOES = ("fill", "colour", "bold", "italic", "underline", "size", "font", "borders", "number", "width", "wrap", "align", "freeze", "filter", "gridlines", "page", "hide")

SYSTEM = """You plan the work of an audit assistant. Read the request, which may be in English, Hindi or Hinglish and badly spelt, and the list of tables. Fill in the plan. Do not calculate anything; Python does the work from your plan.

wants: the request said again in one plain English sentence.
asks: every separate thing the user asks for, in the order of the request. words = copied letter by letter from the request, never from the tables; means = the same in a few English words.
procedures: ready-made checks. Name one ONLY when the request is for exactly that check. For anything else leave the list empty and describe sheets.
sheets: the tables to make for everything the procedures do not do; usually one. each_row = what one row stands for. only = the condition for the rows that are wanted, or empty when all are. order = how they are sorted, or empty. first = how many rows are wanted ("top 5" is 5), or 0 for all.
columns = the columns of the finished table in order: first what names the row, then the figures, then the results. Put in what the user asks for and what is needed to follow it, nothing else. When a usual layout is given below, take its columns too. how = "copy" (rule = the one column of the table it is taken from), "work out" (rule = in words how, with the names of the columns; no Excel functions), or "leave blank" (rule empty) when no table holds it, such as a confirmation, a reference or remarks. Never use another figure in its place.
looks: only the looks the user asks for (colours, bold, borders, fonts, number format, width); words = copied from the request. Empty when none is asked for.
question: one short question ONLY when the request cannot be carried out without the answer. Otherwise empty.

What words usually mean, unless the user says otherwise:
- An age, overdue days or an ageing band: days = period_end minus Due Date (minus the invoice date when there is no due date). A band column holds the sum of the balance of the rows whose days fall in it.
- Columns for two years are never added together. "Total", "largest" and "share" are about the current year only.
- Moved, changed or differs by more than 20%: up or down. only = "Change % > 20 or Change % < -20", with Change % as a column.
- Months, branches or classes "across the top" or side by side: one column for every one of them that the table holds.
- Not done, nobody did it, still open: only = "<the column that is empty for these rows> is blank". The columns say how many cells are empty.
- Late, delayed: days late = the date it was done - the last date for it; only = that is more than 0.
- Prepaid, unexpired: Amount * max(0, End Date - period_end) / (End Date - Start Date + 1), with the real columns.
- Biggest whichever sign: a column "abs(<figure>)", sorted by it.
- Twice, repeated, duplicate: one row per entry, only = "same Party and same Amount more than once", with the names of the real columns.
- Every limit the user names (an amount, a percentage, a number of days) must stand in only or in the rule of a column.
- Net realisable value = quantity x selling price. It is below cost when it is less than the value at cost. Not moved for a time: period_end minus the last issue date."""


@dataclass
class Column:
    name: str
    how: str = "work out"        # copy, work out, leave blank
    source: str = ""             # the column of the client's table, when it is copied
    rule: str = ""               # how it is worked out, in words


@dataclass
class Sheet:
    name: str
    tables: list[str] = field(default_factory=list)
    each_row: str = ""
    columns: list[Column] = field(default_factory=list)
    only: str = ""
    order: str = ""
    first: int = 0               # how many rows are wanted; 0 means all


@dataclass
class Ask:
    words: str
    means: str


@dataclass
class Chart:
    words: str                   # as the user asked for it
    kind: str = "bar"            # pie, bar, line
    sheet: str = ""
    of: str = ""                 # the column that is drawn; empty: the first figure that can be added up


@dataclass
class Plan:
    request: str
    wants: str = ""
    asks: list[Ask] = field(default_factory=list)
    procedures: list[str] = field(default_factory=list)
    sheets: list[Sheet] = field(default_factory=list)
    looks: list[Look] = field(default_factory=list)
    charts: list[Chart] = field(default_factory=list)
    question: str = ""
    asked: dict[str, Any] = field(default_factory=dict)  # what the question is about, when it is one the program asks: {"words", "options"}
    dropped: list[str] = field(default_factory=list)     # what the plan asked for that cannot be done, in words
    cautions: dict[str, str] = field(default_factory=dict)   # column -> why it cannot be certain from these files
    remarks: list[str] = field(default_factory=list)     # what the reply has to say about how the plan was read
    blanks: list[str] = field(default_factory=list)      # columns the files cannot fill, with what is missing
    uncovered: list[str] = field(default_factory=list)   # words of the request no part of the plan speaks for
    doubts: list[str] = field(default_factory=list)      # what a look at the tables finds doubtful and the second answer did not settle
    already: list[str] = field(default_factory=list)            # what a follow-up asks for and the workbook has already
    answers: dict[str, str] = field(default_factory=dict)    # wish -> the part of the plan that answers it, where a second look was needed
    model: str = ""
    checked_by: str = ""                                 # the model that looked whether every wish is delivered
    days: list[str] = field(default_factory=list)        # the messages whose days (before, after, in March) hold for the rows, see when.py
    removed: dict[str, dict[str, Any]] = field(default_factory=dict)      # "remove the cash payments" -> the tests of the rows that have to go, see removal.py
    assumed_end: bool = False                            # nobody named the day everything is counted to, see counted_to
    seconds: float = 0.0

    def told(self) -> dict[str, Any]:
        """The plan for the record of the turn."""
        return {k: v for k, v in asdict(self).items() if v not in ("", [], {}, 0.0)}


# ------------------------------------------------------------------------------------------- what the files look like
def shared(frames: dict[str, Frame]) -> dict[str, Frame]:
    """Sheets with the same headings (one for every month, one for every bank account) put under each other as one more table,
    with the name of the sheet as its first column."""
    groups: dict[tuple[str, ...], list[Frame]] = {}
    for f in frames.values():
        if not f.hidden:
            groups.setdefault((f.source.split(" › ")[0], *f.kinds), []).append(f)
    out: dict[str, Frame] = {}
    for alike in groups.values():
        if len(alike) < SAME_SHEETS:
            continue
        parts = []
        for f in alike:
            part = f.df.copy()
            part.insert(0, "Sheet", f.source.split(" › ")[-1])
            part["_source"] = f.source
            parts.append(part)
        first = alike[0]
        name = f"all_{len(alike)}_{first.name}"[:44].rstrip("_")
        out[name] = Frame(name, f"{first.source.split(' › ')[0]} › {len(alike)} sheets", pd.concat(parts, ignore_index=True), {"Sheet": "text", **first.kinds}, first.letters)
    return out


def _said(texts: Sequence[str]) -> set[str]:
    return {w for t in texts for w in re.findall(r"[a-z]{3,}", t.casefold())}


def ranked(evidence: Evidence, request: str) -> list[Frame]:
    """The tables worth showing, the likeliest first: named in the request, holding figures, long."""
    frames = {**evidence.frames, **shared(evidence.frames)}
    folded = {idkey(n) for s in shared(evidence.frames).values() for n in s.df["_source"].unique()}
    wanted = _said([request])

    def weight(f: Frame) -> float:
        named = len(wanted & _said([f.source, *f.titles])) * 3 + len(wanted & _said(list(f.kinds)))
        alone = idkey(f.source) in folded    # one of many like it: the table that holds them all is shown instead
        return named + min(len(f.df), 400) / 100 + ("number" in f.kinds.values()) - 8 * alone - 4 * f.hidden
    return sorted(frames.values(), key=lambda f: -weight(f))


def outline(evidence: Evidence, request: str, limit: int = OUTLINE_CHARS) -> tuple[str, list[Frame]]:
    """What the model is shown of the files, and the tables it was shown."""
    order = ranked(evidence, request)
    shown: list[Frame] = []

    def kind(f: Frame, c: str) -> str:
        return f"{f.kinds[c]}{blanks.told(f, c)}"
    parts: list[str] = []
    size = 0
    for f in order:
        rows = SAMPLE if len(order) <= 2 else 3 if len(order) <= 5 else 2
        names = list(f.kinds)
        text = [f'Table {len(shown) + 1}: {len(f.df)} rows, from {f.source}' + (f" ({' / '.join(f.titles)[:120]})" if f.titles else ""),
                "  columns: " + " | ".join(f"{c} [{kind(f, c)}]" for c in names[:WIDEST]) + (" | " + " | ".join(names[WIDEST:]) if len(names) > WIDEST else "")]
        text += ["  row: " + " | ".join(_show(r[c])[:28] for c in names[:WIDEST]) for _, r in f.df.head(rows).iterrows()]
        said = "\n".join(text)
        if size + len(said) > limit and shown:
            said = "\n".join(text[:2])
            if size + len(said) > limit:
                break
        parts.append(said)
        shown.append(f)
        size += len(said)
    left = len(order) - len(shown)
    if left:
        parts.append(f"({left} more tables are not shown: " + ", ".join(f.source.split(" › ")[-1] for f in order[len(shown):len(shown) + 12]) + (" …)" if left > 12 else ")"))
    documents: dict[str, list[str]] = {}
    for rule in evidence.rules:
        documents.setdefault(re.split(r" (?:page|paragraph|row) \d| › ", rule.source)[0], []).append(rule.text)
    for name, texts in list(documents.items())[:6]:
        if not any(f.source.startswith(name) for f in evidence.frames.values()):
            parts.append(f"DOCUMENT {name}: " + " ".join(texts)[:350])
    return "\n".join(parts), shown


# ------------------------------------------------------------------------------------------- the form
def _text(limit: int = 200) -> dict[str, Any]:
    return {"type": "string", "maxLength": limit}


def _list(of: dict[str, Any], most: int) -> dict[str, Any]:
    return {"type": "array", "items": of, "maxItems": most}


def _form(**fields: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": fields, "required": list(fields)}


def schema(tables: Sequence[str], without: Sequence[str] = ()) -> dict[str, Any]:
    column = _form(name=_text(60), how={"type": "string", "enum": ["copy", "work out", "leave blank"]}, rule=_text(200))
    sheet = _form(name=_text(60), tables=_list({"type": "string", "enum": list(tables) or ["none"]}, 4), each_row=_text(80), columns=_list(column, 16), only=_text(160), order=_text(80), first={"type": "integer", "minimum": 0, "maximum": 1000})
    ready = [p for p in PROCEDURES if p not in without]
    look = _form(words=_text(80), part={"type": "string", "enum": list(PARTS)}, do={"type": "string", "enum": list(DOES)}, value=_text(40), at=_text(60))
    return _form(wants=_text(260), asks=_list(_form(words=_text(160), means=_text(70)), 10), procedures=_list({"type": "string", "enum": ready or ["none"]}, 4 if ready else 0),
                 sheets=_list(sheet, 5) | ({} if ready else {"minItems": 1}), looks=_list(look, 10), question=_text(160 if ready else 0))


# One example on a subject far from any audit, so that it shows the form and gives no answer away.
_EXAMPLE = (("Table 1: 212 rows, from trips.xlsx › Log\n  columns: Vehicle [text] | Trip Date [date] | Driver [text] | Litres [number] | Diesel Cost [number]\n  row: HR-55 | 2025-05-03 | Ramesh | 40 | 3,720\n\n"
             "REQUEST: may ke trips ka gaadi wise diesel ka kharcha nikalo sabse jyada upar, sirf top 3, total ka % bhi aur driver ki sign ka column. heading yellow karna"),
            {"wants": "Diesel cost of the trips of May for each vehicle, the three highest first, with the share of the total and a column for the driver's signature, under a yellow header.",
             "asks": [{"words": "may ke trips ka", "means": "only trips of May"}, {"words": "gaadi wise diesel ka kharcha nikalo", "means": "diesel cost per vehicle"}, {"words": "sabse jyada upar, sirf top 3", "means": "three highest, highest first"},
                      {"words": "total ka % bhi", "means": "share of the total"}, {"words": "driver ki sign ka column", "means": "column for the driver's signature"}, {"words": "heading yellow karna", "means": "yellow header"}],
             "procedures": [],
             "sheets": [{"name": "Diesel by vehicle", "tables": ["Table 1"], "each_row": "vehicle",
                         "columns": [{"name": "Vehicle", "how": "copy", "rule": "Vehicle"}, {"name": "Diesel cost", "how": "work out", "rule": "sum of Diesel Cost for the vehicle"},
                                     {"name": "Share of total %", "how": "work out", "rule": "Diesel cost / sum of Diesel Cost of all rows of the table * 100"}, {"name": "Driver's signature", "how": "leave blank", "rule": ""}],
                         "only": "Trip Date in May", "order": "Diesel cost, highest first", "first": 3}],
             "looks": [{"words": "heading yellow karna", "part": "header", "do": "fill", "value": "yellow", "at": ""}], "question": ""})


def _prompt(request: str, files: str, hints: str, earlier: str = "", without: Sequence[str] = ()) -> list[dict[str, str]]:
    ready = "\n".join(f"- {name}: {what}" for name, (what, _) in PROCEDURES.items() if name not in without)
    return [{"role": "system", "content": SYSTEM + "\n\nReady-made checks:\n" + (ready or "none for this request: describe the sheets that answer it")},
            {"role": "user", "content": _EXAMPLE[0]}, {"role": "assistant", "content": json.dumps(_EXAMPLE[1], separators=(",", ":"))},
            {"role": "user", "content": f"{files}\n\n{hints}" + (f"DONE BEFORE in this chat, only to understand words like 'it' or 'the same': {earlier}\n\n" if earlier else "") + f"REQUEST: {request}" + _in_figures(request)}]


def _in_figures(request: str) -> str:
    """The amounts of a message as figures, so that the model has none to work out."""
    said = amounts.said(request)
    return "\n(" + ", ".join(f"{words} = {value:.10g}" for words, value in said.items()) + ")" if said else ""


def _scaled(sheet: Sheet, request: str, stood: str = "") -> None:
    """20 lakh written down as 200000 is a slip of the model: the figure the user said is put back."""
    said = {*amounts.said(request).values(), *(float(x.replace(",", "")) for x in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w.])", request) if len(x) > 3)}
    before = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", stood)}
    if not said:
        return

    def right(m: re.Match[str]) -> str:
        value = float(m.group().replace(",", ""))
        meant = [v for v in said if v and value >= 1000 and v != value and value not in said | before and any(abs(v / value - 10.0 ** k) < 1e-9 * 10.0 ** k for k in (-3, -2, -1, 1, 2, 3))]
        return f"{meant[0]:.10g}" if len(meant) == 1 else m.group()
    figure = r"(?<![\w.\-/])\d[\d,]*(?:\.\d+)?(?![\w\-/])"
    sheet.only = re.sub(figure, right, sheet.only)
    for c in sheet.columns:
        if re.search(r"[<>]|\bif\b|\bwhere\b", c.rule):
            c.rule = re.sub(figure, right, c.rule)


_IN_TOTAL = re.compile(r"\b(?:total|totall?ing|in all|altogether|overall|combined|kul|sum)\b|कुल", re.I)


def _of_the_total(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """"Vendors paid more than 20 lakh in total": the limit is one for the total of the vendor, not for a single payment."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or not sheet.only or re.search(r"\bor\b", sheet.only) or not _IN_TOTAL.search(request) or not rules.adds_up(sheet, f):
        return
    parts = []
    for part in re.split(r"\s+and\s+", sheet.only):
        m = re.fullmatch(r"\s*(.+?)\s*(<=|>=|<|>|\bis (?:more|less|greater) than\b|\b(?:more|less|greater) than\b|\babove\b|\bbelow\b)\s*([\d,.]+)\s*", part, re.I)
        source = next((k for k, kind in f.kinds.items() if m and kind == "number" and idkey(k) == idkey(m.group(1))), "")
        total = next((c.name for c in sheet.columns if source and c.how == "work out" and re.fullmatch(rf"(?:the )?(?:sum|total) of {re.escape(source)}(?: for .+| per .+| of (?:the|each) .+)?", c.rule.strip(), re.I)), "")
        parts.append(f"{total} {m.group(2)} {m.group(3)}" if m and total else part)
    sheet.only = " and ".join(parts)


_PAPER = re.compile(r"\bwork\w*\W{0,2}pap\w*|\bw\W?ps?\b|\bworkings?\b|\bschedules?\b|\blead\b|वर्क|कार्यपत्र|शेड्यूल", re.I)   # only whether a usual layout is shown


def layout_for(request: str, shown: Sequence[Frame]) -> Any:
    """How a working paper on this subject is usually laid out, from the program's own notes; None when no working paper is asked for."""
    if not _PAPER.search(request):
        return None
    return knowledge.layout(" ".join([request, request, *(w for f in shown[:2] for w in (f.source, *f.titles, *f.kinds))]))


def _put_back(plan: Plan, note: Any, frames: Sequence[Frame] = ()) -> None:
    """Columns of the usual layout the plan left out, where they belong. The user's own columns stay as they are."""
    if note is None or len(plan.sheets) != 1:
        return
    sheet = plan.sheets[0]

    def telling(text: str) -> list[str]:
        little = {"and", "of", "the", "per", "as", "a", "on", "by", "for", "from", "in", "to", "number", "no", "balance"}
        return [w[:6] for w in re.findall(r"[a-z0-9]+", text.casefold()) if w not in little]

    def named(name: str) -> int | None:
        """The planned column that is this one: it has the word that tells it from the others (the last: "confirmation", "ref")."""
        mark = telling(name)[-1]
        return next((n for n, c in enumerate(sheet.columns) if any(w.startswith(mark) or len(w) > 2 and mark.startswith(w) for w in telling(c.name))), None)
    at = len(sheet.columns)
    for name in reversed(note.columns):
        bare = re.sub(r"\(.*?\)", "", name).strip()
        there = named(bare)
        if there is not None:
            at = min(at, there)
            mark, source = telling(bare)[-1], telling(sheet.columns[there].source)
            if bare in note.rules and (sheet.columns[there].how != "copy" or not any(w.startswith(mark) for w in source)):      # a copy of "Type of account" is no class
                sheet.columns[there].how, sheet.columns[there].rule = "work out", note.rules[bare]
        elif bare in note.blank:
            sheet.columns.insert(at, Column(_titled(bare), "leave blank"))
        elif re.search(r"difference|class|ref", bare):
            sheet.columns.insert(at, Column(_titled(bare), "work out", "", note.rules.get(bare) or name[len(bare):].strip(" ()") or bare))
    heads = " | ".join(c for f in frames for c in f.kinds)
    for caution in note.cautions:
        there = named(caution["column"])
        if there is not None and not re.search(caution["unless"], heads, re.I):
            plan.cautions[sheet.columns[there].name] = caution["say"]


def _titled(name: str) -> str:
    return name[:1].upper() + name[1:]


# ------------------------------------------------------------------------------------------- held against the files
_LITTLE = frozenset("""a an the of for in on at to by with from and or as is are was be it its this that these those please pls plz kindly me my our i we you your can could would will shall
should also just do does make made create prepare give need want get got help so then now all any some file files excel sheet sheets data attached here there using use add adding portion part
which what who whom whose has have had been being there their they them not nothing name named names naam call called title titled out over top rupee rupees rs inr each every
put keep place paisa paise paiso money rupaye rupaya jin jinme jinmein jinka jinki jinke unki unka unke un kaun kaunsa kaunse kaunsi kitna kitne kitni abhi tak wahi sirf only sab saare sabhi hisaab hisab sath saath liye taki
workpaper workpapers workpapper working workings work paper papers wp table tables list report format column columns
karo kar karna karke do dena dijiye de bana banao banado banaiye bhi aur ya ka ki ke ko se me mein mai main hai hain ho ek is iss us wala wali wale jo jisme isme isse mujhe chahiye tha thi isko usko inko unko iska iski iske uska uski uske inka unka yeh ye wo woh check verify find see koi kuch nahi nahin hua hui hue to sirf yahan wahan dekho dekh lo batao bata dikhao dikha nikalo nikal sab hum
का की के को से में पर और भी है हैं हो करो करें कर करना बनाओ बनाएं बनाइए बना यह ये इस इन वह दो दें दीजिए दीजिये दे कृपया मुझे हमें चाहिए जो एक ही तो या नहीं क्या please hi hello sir dear thanks thank""".split())


_STRAY = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]+")   # the model slips a Chinese word in now and then


def _bare(text: str) -> list[str]:
    return wording.split(text)


def year_end(evidence: Evidence, request: str) -> Any:
    """The last day of the period the files or the message speak of, or None."""
    from audit_agent.workpapers.readers import period_end_in
    texts = [request, *(t for f in list(evidence.frames.values())[:40] for t in (*f.titles, f.source)), *(r.text for r in evidence.rules[:40])]
    return period_end_in(texts)


_AHEAD = re.compile(r"\b(?:due|maturity|matures|expiry|expires|valid|renewal|end|upto|till)\b", re.I)      # dates that may lie after the period


_MONTHS_SAID = {name: n for n, names in enumerate(("jan जनवरी", "feb फरवरी फ़रवरी", "mar मार्च", "apr अप्रैल", "may मई", "jun जून", "jul जुलाई", "aug अगस्त", "sep सितंबर सितम्बर", "oct अक्टूबर", "nov नवंबर नवम्बर", "dec दिसंबर दिसम्बर"), 1)
                for name in names.split()}
_A_DAY = rf"(\d{{1,2}})(?:st|nd|rd|th)?[\s./-]+(\d{{1,2}}|{wording.LETTER}+)\.?[\s,./-]+(\d{{4}}|\d{{2}})(?![\d.])"
_TO_A_DAY = re.compile(rf"\b(?:as (?:on|at|of)|up ?to|till|until|ending|ended(?: on)?)\s+(?:the )?{_A_DAY}|(?<![\d./-]){_A_DAY}\s+(tak|ko|तक|को)(?!{wording.LETTER})", re.I)


def day_said(text: str) -> Any:
    """The day a message says everything is counted to ("as on 30 June 2025", "30 June 2025 tak", "30 जून 2025 तक"), or None."""
    for m in _TO_A_DAY.finditer(unicodedata.normalize("NFC", text)):
        d, month, y = (m.group(n) or m.group(n + 3) for n in (1, 2, 3))
        n = int(month) if month.isdigit() else next((n for name, n in _MONTHS_SAID.items() if month.casefold().startswith(name)), 0)
        try:
            day = date(int(y) + (2000 if len(y) == 2 else 0), n, int(d))
        except ValueError:
            continue
        if (m.group(7) or "").casefold() in ("ko", "को") and (day + timedelta(days=1)).day != 1:
            continue                                     # "5 June 2025 ko jo payment hua" is the day of something, not that of the paper
        return day
    return None


def counted_to(evidence: Evidence, request: str) -> tuple[Any, str]:
    """(the day everything is counted to, what has to be said about it). Where neither the files nor the message name a period, it is
    the year end after the last entry, and the reply says so: a day nobody named must not pass for a known one."""
    ends = day_said(request) or year_end(evidence, request)
    if ends:
        return ends, ""
    last = max((d for f in evidence.frames.values() for c, kind in f.kinds.items() if kind == "date" and not _AHEAD.search(c) for d in [f.df[c].max()] if d == d and d is not None), default=None)
    if last is None:
        return None, ""
    day = date(last.year + (last.month > 3), 3, 31)
    if day > date.today():
        day = (last + pd.offsets.MonthEnd(0)).date()
    return day, f"Your files name no period end. I counted up to {day:%d-%m-%Y}, because the last entry is of {last:%d-%m-%Y}. If another date is right, tell me the date."


def left_out(request: str, asks: Sequence[Ask], plan_words: str = "") -> list[str]:
    """Words of the request that no wish of the plan quotes, in the order they stand, as short phrases."""
    quoted = {w for a in asks for w in _bare(a.words)} | set(_bare(plan_words))
    out: list[list[str]] = [[]]
    for word in _bare(request):
        if word in quoted or word in _LITTLE or len(word) < 3 and not word.isdigit() or get_close_matches(word, quoted, 1, 0.85):
            if out[-1]:
                out.append([])
        else:
            out[-1].append(word)
    return [" ".join(x) for x in out if x]


def _column(name: str, frames: Sequence[Frame]) -> str:
    """The real column a rough name means, or an empty string."""
    names = [c for f in frames for c in f.kinds]
    if name in names:
        return name
    by_key = {idkey(c): c for c in names}
    bare = idkey(re.sub(r"^.*[.›:]\s*", "", name)) if idkey(name) not in by_key else idkey(name)
    if bare in by_key:
        return by_key[bare]
    close = get_close_matches(bare, by_key, 1, 0.86)
    return by_key[close[0]] if close else ""


_EVIDENCE = (("confirm", "confirmation"), ("physical", "physical count"), ("counted", "physical count"), ("approv", "approval"), ("signed", "signature"), ("subsequent", "receipts after the period"),
             ("after year end", "receipts after the period"), ("after the year end", "receipts after the period"), ("last year", "figures of last year"), ("previous year", "figures of last year"))


def _evidence_missing(column: Column, frames: Sequence[Frame]) -> str:
    """What a column claims to show and no table holds: a "Balance confirmed" filled with the balance of the ledger would be made up."""
    name = column.name.casefold()
    heads = " | ".join([c.casefold() for f in frames for c in f.kinds] + [t.casefold() for f in frames for t in (*f.titles, f.source)])
    for mark, what in _EVIDENCE:
        if mark in name and mark not in heads:
            if "last year" in mark or "previous" in mark:
                if sum(bool(re.search(r"\b(?:20)?\d\d\s*[-–/]\s*\d\d\b|\b20\d\d\b|\bpy\b|\bprev|\blast\b|\bprior\b", c, re.I)) for f in frames for c in f.kinds):
                    continue
            return what
    return ""


def _in_full(column: Column, columns: Sequence[Column], deep: int = 3) -> str:
    """The rule of a column with the rules of the columns it names put in their place."""
    rule = column.rule
    for c in sorted(columns, key=lambda c: -len(c.name)):
        if c is not column and c.how != "leave blank" and len(c.name) > 2 and deep and re.search(rf"(?<!\w){re.escape(c.name)}(?!\w)", rule):
            rule = re.sub(rf"(?<!\w){re.escape(c.name)}(?!\w)", f"({c.source or _in_full(c, columns, deep - 1)})".replace("\\", r"\\"), rule)
    return rule


def _years_added(column: Column, frames: Sequence[Frame]) -> list[str]:
    """The year columns a rule puts together into one figure, which never means anything; the latest first."""
    from audit_agent.workpapers.readers import _is_period_heading, period_of
    named = [c for f in frames for c in f.kinds if f.kinds[c] == "number" and c in column.rule and _is_period_heading(c)]
    rest = column.rule
    for c in named:
        rest = rest.replace(c, " ")
    adds = re.search(r"\+|\bsum\b|\badd|\btotal|\bplus\b", rest, re.I) and not re.search(r"\bless\b|\bminus\b|[-−/%]|\bchange|\bdiffer|\bincrease|\bcompar|\bgrowth|\baverage", rest, re.I)
    return sorted(named, key=lambda c: str(period_of(c)), reverse=True) if len(named) > 1 and adds else []


def _look(raw: dict[str, Any], request: str) -> Look | None:
    """One look of the plan as the program's own instruction, or None when it cannot be told what it means."""
    part, do, value, at = raw["part"], raw["do"], str(raw["value"]).strip(), str(raw["at"]).strip()
    subject = {"totals": "total row", "figures": "figures", "text": "text", "tab": "tab"}.get(part, part)
    said = {"fill": f"make the {subject} {value}", "colour": f"make the {subject} text {value}", "bold": f"make the {subject} bold", "italic": f"make the {subject} italic", "underline": f"underline the {subject}",
            "borders": f"{'remove' if re.search('no|remove|without', value, re.I) else 'add'} borders", "font": f"change the font to {value}", "size": f"make the {subject} font size {value}", "number": f"show the figures {value}",
            "width": f"make the columns {value or 'wider'}", "wrap": "wrap the text", "align": f"align the {subject} {value}", "freeze": "freeze the header", "filter": "add a filter", "gridlines": f"{value or 'hide'} the gridlines",
            "page": f"make the page {value}", "hide": f"hide the {subject} {at}"}[do]
    found = [w for w in corrections.read(said, corrections.Known([], set(), [])) if isinstance(w, Look)]
    exact = [w for w in found if w.do == do] or found
    if not exact:
        return None
    look = exact[0]
    if part in PARTS and do in ("fill", "colour", "bold", "italic", "underline", "size", "align"):
        look.part = part
    look.at, look.words = look.at or (at if part in ("column", "row", "cell") else ""), request
    return look


def colours_named(text: str, every: bool = False) -> Any:
    """The colours a text names, in English, Hindi or Hinglish, by their English names; with ``every`` one entry for each time."""
    found = [m.group("name") for m in corrections._COLOUR.finditer(corrections.plain(text))]
    return found if every else set(found)


def looks_said(request: str) -> list[Look]:
    """The looks the program reads out of the message by itself: a second reader beside the model."""
    try:
        return [w for w in corrections.read(request, corrections.Known([], set(), [])) if isinstance(w, Look)]
    except Exception:  # a sentence it was not made for
        return []


_LOOKS_LIKE = re.compile(r"colou?r|rang|रंग|bold|mota|border|line|font|format|size|width|wide|highlight|shad|background|italic|underline|align|cent(?:er|re)|freeze|filter|decimal|comma|style|theme|design|look|print|page|logo|merge|hide|"
                         r"\b(?:red|green|blue|yellow|orange|pink|purple|grey|gray|black|white|brown|laal|lal|hara|neela|peela|kala|safed)\b", re.I)
_CHART = re.compile(r"\b(pie|bar|line|column|trend|doughnut|donut)?[\s-]*(?:charts?|graphs?)\b(?!\s+of\s+accounts?)|(?:ग्राफ|चार्ट)", re.I)


def _drawn(plan: Plan) -> None:
    """Charts that were asked for are drawn by the program from the finished table; a sheet planned for one is not needed."""
    asked = [a for a in plan.asks if (_CHART.search(a.words) or _CHART.search(a.means)) and not re.search(r"\b(?:control|organi[sz]ation|flow)\s+chart", f"{a.words} {a.means}", re.I)]
    if not asked and (said_so := _CHART.search(re.sub(r"\b(?:control|organi[sz]ation|flow)\s+chart\w*", " ", plan.request, flags=re.I))):      # the model forgot it, or took it for a look
        asked = [Ask(said_so.group().strip(), plan.request)]
    if not asked:
        return
    tables = [s for s in plan.sheets if not _CHART.search(s.name)] or plan.sheets
    if not tables:
        return
    plan.sheets = tables
    for a in asked:
        kinds = [m.group(1).casefold() for t in (a.words, a.means) for m in _CHART.finditer(t) if m.group(1)]
        kind = {"pie": "pie", "doughnut": "pie", "donut": "pie", "line": "line", "trend": "line"}.get(kinds[0] if kinds else "", "bar")
        said = set(_bare(f"{a.words} {a.means}"))
        sheet = max(tables, key=lambda s: len(said & set(_bare(" ".join([s.name, *(c.name for c in s.columns)])))))
        column = max((c for c in sheet.columns if c.how != "leave blank"), key=lambda c: len(said & set(_bare(c.name)) - _LITTLE), default=None)
        plan.charts.append(Chart(a.words, kind, sheet.name, column.name if column is not None and said & set(_bare(column.name)) - _LITTLE else ""))


_ASKING = frozenset("have has had did does received want would like any if whether same".split())


def check(raw: dict[str, Any], request: str, shown: Sequence[Frame], earlier: str = "", stood: str = "") -> tuple[Plan, list[str]]:
    """The plan as far as it holds against the files, and what is wrong with it in words the model can act on. ``stood``: the plan before a
    change, whose figures are not up for correction."""
    by_name = {f"Table {n}": f for n, f in enumerate(shown, 1)}
    if not _STRAY.search(request):
        raw = json.loads(_STRAY.sub("", re.sub(r"\s*纸", " paper", json.dumps(raw, ensure_ascii=False))))
    plan = Plan(request, str(raw.get("wants") or "").strip(), days=[request])
    wrong: list[str] = []
    typed = set(_bare(request))
    for a in raw.get("asks") or []:
        words = _bare(str(a.get("words") or ""))
        if words and sum(w in typed for w in words) >= 0.6 * len(words):   # quoted from the message, not from the tables
            plan.asks.append(Ask(str(a["words"]).strip(), str(a["means"]).strip()))
    plan.procedures = [p for p in dict.fromkeys(raw.get("procedures") or []) if p in PROCEDURES]
    plan.question = str(raw.get("question") or "").strip()
    for one in raw.get("sheets") or []:
        frames = [by_name[t] for t in dict.fromkeys(one.get("tables") or []) if t in by_name]
        whole = [f for f in frames if "_source" in f.df]
        frames = [f for f in frames if not any(f is not w and f.source in set(w.df["_source"]) for w in whole)] or frames      # a sheet that stands in the table of all of them
        sheet = Sheet(str(one["name"]).strip() or "Working", [f.name for f in frames], str(one["each_row"]).strip(), [], str(one["only"]).strip(), str(one["order"]).strip(), int(one.get("first") or 0))
        if not frames and shown:
            wrong.append(f'Sheet "{sheet.name}" names no table to work from. Tables: {", ".join(by_name)}.')
        for c in one.get("columns") or []:
            said = str(c["rule"]).strip()
            if c["how"] == "leave blank" and re.search(r"\bif\b|\bsame\b|\bwhen\b|[<>=*/+]|\s[-–]\s", said) and any(re.search(rf"(?<!\w){re.escape(k)}(?!\w)", said, re.I) for f in frames for k in f.kinds):
                c = {**c, "how": "work out"}             # it says itself how the column follows from the tables
            column = Column(str(c["name"]).strip(), c["how"], *((said, "") if c["how"] == "copy" else ("", said if c["how"] == "work out" else "")))
            if not column.name or any(idkey(column.name) == idkey(x.name) for x in sheet.columns):
                continue
            if column.how == "copy":
                real = _column(column.source or column.name, frames) or _column(column.name, frames)
                named = [k for f in frames for k in f.kinds if len(k) > 2 and k.casefold() in said.casefold()]
                if len({*named}) > 1 and idkey(said) != idkey(real):   # "Bank Name and Account No": two columns make it up
                    column.how, column.source, column.rule = "work out", "", said
                elif real:
                    column.source = real
                else:
                    column.how, column.source, column.rule = "work out", "", said
            if column.how != "leave blank" and (lacks := _evidence_missing(column, frames)):
                column.how, column.source, column.rule = "leave blank", "", ""
                plan.blanks.append(f"{column.name}: the files hold no {lacks}")
            sheet.columns.append(column)
        for c in sheet.columns:
            if years := _years_added(Column(c.name, c.how, c.source, _in_full(c, sheet.columns)), frames):         # two years put together mean nothing: the current one is taken, and said
                there = next((x for x in sheet.columns if x is not c and x.how == "copy" and x.source == years[0]), None)
                if there is not None:                    # the current year stands there already
                    sheet.columns = [x for x in sheet.columns if x is not c]
                    for x in sheet.columns:
                        x.rule = re.sub(rf"(?<!\w){re.escape(c.name)}(?!\w)", there.name, x.rule)
                    continue
                c.how, c.source, c.rule = "copy", years[0], ""
                plan.remarks.append(f"“{c.name}” is about {years[0]} only.")
        _scaled(sheet, request, stood)
        _of_the_total(sheet, request, frames)
        _right_way(sheet, [request, *(a.words for a in plan.asks), *(a.means for a in plan.asks)])
        condition = set(_bare(sheet.only)) - _LITTLE
        limits = set(re.findall(r"\d+(?:\.\d+)?", sheet.only))
        if condition and any(len(condition & set(_bare(c.rule))) >= 0.7 * len(condition) and limits <= set(re.findall(r"\d+(?:\.\d+)?", c.rule))
                             and re.search(r"[<>=]|\b(?:if|when|where|whether|than|is|are|yes|before|after|above|below|over|under|exceeds?)\b", c.rule, re.I) for c in sheet.columns):       # "Spent - Budget" shows a figure and picks no rows
            sheet.only = ""     # a column says which class a row belongs to: then the rows of the other classes stay in
        if rules.REPEATS.search(sheet.only) and len(sheet.columns) > 2:       # the list holds nothing but repeated entries: a column that says so again is empty talk
            sheet.columns = [c for c in sheet.columns if not re.fullmatch(r"(?:is |possible )?(?:duplicated?s?|repeated|twice)(?: entry| invoice| flag|\?)*", c.name.strip(), re.I)]
        if sheet.columns:
            plan.sheets.append(sheet)
        else:
            wrong.append(f'Sheet "{sheet.name}" has no columns.')
        for c in sheet.columns:
            if re.search(r"[-+*/]\s*(?:if|when|where)\b", c.rule, re.I):
                wrong.append(f'The rule of "{c.name}" ({c.rule}) mixes a sum with a condition and cannot be carried out. Write "<column> if <condition> otherwise 0", "sum of <column> where <condition>", or put the condition into only.')
    spoken = [request, *(a.words for a in plan.asks)]
    for r in raw.get("looks") or []:
        quoted = [w for w in _bare(str(r.get("words") or "")) if w not in _LITTLE]
        if not quoted or sum(w in typed for w in quoted) < 0.6 * len(quoted):
            continue                                                       # nobody asked for it
        spoken.append(str(r["words"]))
        if _CHART.search(f"{r['words']} {r['value']}") and not colours_named(f"{r['words']} {r['value']}"):
            continue                                                       # a chart is drawn from the table, it is no look of a cell
        if r["do"] in ("fill", "colour") and not colours_named(request) and not re.search(r"colou?r|highlight|shade|\brang|रंग|हाइलाइट", request, re.I):
            continue                                                       # "head wise" is no wish for a yellow header
        if r["do"] in ("fill", "colour") and (named := colours_named(request)) and not colours_named(str(r["value"])) & named:
            own = colours_named(str(r["words"])) or named                   # "नारंगी" is orange, whatever the model makes of it
            if len(own) != 1:
                continue
            r = {**r, "value": next(iter(own))}
        look = _look(r, request)
        if look is not None and look.do == "colour" and look.part in ("text", "figures") and isinstance(look.value, tuple) and str(look.value[0]).upper() == "FFFFFF":
            look.part = "header"                                           # white words on white paper cannot be read: the heading was meant
        if look is not None and not any((x.part, x.do, x.at) == (look.part, look.do, look.at) for x in plan.looks):
            plan.looks.append(look)
        elif look is None and str(r["value"]).strip() and str(r["value"]).casefold() in request.casefold():     # asked for in these words, and not known here
            plan.dropped.append(f"the look “{r['part']} {r['do']} {r['value']}”".replace("  ", " "))
    if not plan.asks and any(w not in _LITTLE for w in _bare(request)):    # the model quoted nothing: the whole message is one wish
        plan.asks.append(Ask(request.strip(), plan.wants))
    for look in [x for part in dict.fromkeys(spoken) for x in looks_said(part) if x.do in DOES]:   # said in so many words and missed by the model
        shade: Any = look.value if look.do in ("fill", "colour") else None
        used = sum(x.value == shade for x in plan.looks) if shade else 0
        if used and used >= max(1, sum(base in str(shade[1]) for base in colours_named(request, every=True))):
            continue                                                       # the model has given this colour its place
        if not any((x.part, x.do) == (look.part, look.do) for x in plan.looks):
            plan.looks.append(look)
    if not plan.asks and not earlier:
        plan.sheets, plan.procedures = [], []                              # "prepare it": there is nothing in it to go by
        plan.question = plan.question or "What should I make from these files? For example: a working paper, a list, a summary or a check."
        return plan, []
    if plan.question and not (plan.procedures or plan.sheets):
        echo = set(_bare(plan.question)) - _LITTLE - _ASKING
        if echo and len(echo & set(_bare(f"{plan.wants} {request}"))) >= 0.75 * len(echo) and not re.search(r"\bwhich\b|\bwhat\b|\bor\b", plan.question, re.I):
            wrong.append("The question only says the request again. The tables can answer it: describe the sheet that shows the answer.")      # asked back, not unclear
    if not (plan.procedures or plan.sheets or plan.question):
        wrong.append("The plan does nothing: name a ready-made check, describe a sheet, or ask a question.")
    for a, figure in _limits_lost(plan, request):
        wrong.append(f'The user says "{a.words}", but {figure} stands nowhere in the plan. Put the condition into only, or into the rule of a column.')
    plan.uncovered = left_out(request, plan.asks, " ".join([*spoken[1:], *(x for s in plan.sheets for x in (s.name, s.only, *(f"{c.name} {c.source}" for c in s.columns)))]))
    return plan, wrong


# ------------------------------------------------------------------------------------------- asking the model
_RATE = re.compile(r"\brates?\b|\bprices?\b|\bper (?:unit|piece|kg|item|nos?)\b|\bmrp\b|/unit\b", re.I)
_COMPARES = re.compile(r"<|>|\b(?:less|lower|more|higher|greater) than\b|\b(?:below|above|exceeds?)\b", re.I)


def _like_with_like(sheet: Sheet, frames: Sequence[Frame]) -> None:
    """A whole amount (quantity times price) is never held against a rate for one piece: the rate is taken times the quantity too."""
    figures = [c for f in frames for c, kind in f.kinds.items() if kind == "number"]
    amounts: dict[str, str] = {}                         # worked-out column -> the quantity in it
    for c in sheet.columns:
        held = [x for x in sorted(figures, key=len, reverse=True) if c.how == "work out" and x in c.rule]
        rates, others = [x for x in held if _RATE.search(x)], [x for x in held if not _RATE.search(x)]
        if len(rates) == 1 and len(others) == 1 and re.search(r"[*×]|\btimes\b|multiplied", c.rule):
            amounts[c.name] = others[0]
    for name, quantity in amounts.items():
        for c in sheet.columns:
            if c.name == name or c.how != "work out" or name not in c.rule or not (_COMPARES.search(c.rule) or re.search(r" [-–−] |\bless\b|\bminus\b", c.rule)):
                continue
            for rate in [x for x in figures if _RATE.search(x) and re.search(rf"(?<!\w){re.escape(x)}(?!\w)", c.rule)]:
                if quantity not in c.rule:
                    c.rule = re.sub(rf"(?<!\w){re.escape(rate)}(?!\w)", f"({quantity} * {rate})", c.rule)
        if sheet.only and name in sheet.only and quantity not in sheet.only:
            for rate in [x for x in figures if _RATE.search(x)]:
                sheet.only = re.sub(rf"(?<!\w){re.escape(rate)}(?!\w)", f"({quantity} * {rate})", sheet.only)


def _listed(sheet: Sheet) -> None:
    """A sheet named after a condition ("Items with NRV < Cost") that has the condition only as a yes/no column lists the rows it holds for."""
    tests = [c for c in sheet.columns if c.how == "work out" and _COMPARES.search(c.rule) and "'" not in c.rule and not re.search(r"\b(?:sum|count|number|total) of\b", c.rule, re.I)]
    if len(tests) == 1 and not sheet.only and set(_bare(tests[0].name)) and (set(_bare(tests[0].name)) <= set(_bare(sheet.name)) or _COMPARES.search(sheet.name)):
        sheet.only = tests[0].rule


_AGE_BANDS = re.compile(r"\bage?ing\b|\bage\b.*\b(?:band|bucket|bracket|analysis|slab)|\boverdue (?:band|bucket|slab)", re.I)
_USUAL_BANDS = (30, 60, 90, 180)


_INTEREST = re.compile(r"\binterest\b|\bbyaa?j\b|\bbyaaj\b|ब्याज", re.I)


def _runs_with_time(sheet: Sheet, plan: Plan, frames: Sequence[Frame]) -> None:
    """Interest on what is overdue: amount x rate x days / 365 for every entry. A rate on the bare amount is a whole year's interest."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or "date" not in f.kinds.values():
        return
    several = rules.adds_up(sheet, f)
    for c in sheet.columns:
        if c.how != "work out" or not _INTEREST.search(c.name) or not several and re.search(r"\bdays?\b|\bmonths?\b", c.rule, re.I):
            continue
        said = next((t for t in (c.rule, *(a.words for a in plan.asks if _INTEREST.search(f"{a.words} {a.means}"))) if re.search(r"\d+(?:\.\d+)?\s*(?:%|per ?cent|/\s*100\b)|0\.\d+", t)), "")
        rate = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|per ?cent|/\s*100\b)", said, re.I)
        part = re.search(r"(?<!\d)0\.\d+", said)
        figures = [k for k, kind in f.kinds.items() if kind == "number"]
        amount = next((k for k in sorted(figures, key=len, reverse=True) if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule)), "") or next((x.source for x in sheet.columns if x.source in figures), "")
        if not amount or not (rate or part):
            continue
        percent = float(rate.group(1)) if rate else float(part.group()) * 100 if part else 0.0
        c.rule = ("sum of " if several else "") + f"{amount} * {percent:g} / 100 * {rules.OVERDUE} / 365"
        plan.remarks.append(f"“{c.name}” is simple interest of {percent:g}% a year on {amount} for the days each entry is overdue (365 days to the year).")


def _spread_bands(sheet: Sheet, plan: Plan, frames: Sequence[Frame]) -> None:
    """One column called "ageing bands" stands for several, one for each band of days."""
    money = [c for f in frames if f.name in sheet.tables or not sheet.tables for c, kind in f.kinds.items() if kind == "number"]
    if not money or not any(kind == "date" for f in frames for kind in f.kinds.values()):
        return
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is not None and any(re.search(r"\bage?ing\b", f"{a.means} {a.words}", re.I) for a in plan.asks) and rules.adds_up(sheet, f) \
            and not any(re.search(r"\bdays\b[^\d]*[<>]", c.rule) or c.how != "leave blank" and re.search(r"\d", c.name) and re.search(r"\bdays?\b|\d\s*(?:-|to)\s*\d", c.name, re.I) or _AGE_BANDS.search(c.name) for c in sheet.columns):
        at = next((n for n, c in enumerate(sheet.columns) if c.source in money), len(sheet.columns) - 1) + 1          # an ageing of customers is known by its bands
        sheet.columns = [c for c in sheet.columns if not (c.how == "work out" and re.fullmatch(r"(?:no\.? of |number of |overdue |outstanding )*(?:days?|age)(?: overdue| outstanding| past due)?", c.name.strip(), re.I))]
        sheet.columns.insert(min(at, len(sheet.columns)), Column("Ageing bands", "work out", "", "bands of days"))
    for c in list(sheet.columns):
        if c.how != "work out" or not _AGE_BANDS.search(c.name) or re.search(r"\d", c.name) or "'" in c.rule or not re.search(r"band|bucket|slab|bracket|analysis|ageing", f"{c.name} {c.rule}", re.I) or re.search(r"\bdays?\b", c.name, re.I):
            continue
        said = [int(x) for x in re.findall(r"\d+", " ".join(a.words for a in plan.asks if re.search(r"\d+\s*(?:-|to|/|,|se)\s*\d+", a.words)))]
        ends = sorted({x for x in said if x % 10 == 0 or x in (45, 365)}) or list(_USUAL_BANDS)
        amount = next((k for k in money if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule)), "") or next((x.source for x in sheet.columns if x.source in money), "") or next((k for k in money if re.search(r"balance|outstanding", k, re.I)), money[-1])
        bands = [Column(f"{low + 1 if low else 0}-{high} days", "work out", "", f"sum of {amount} where " + (f"days > {low} and days <= {high}" if low else f"days <= {high}")) for low, high in zip([0, *ends], ends)]
        bands.append(Column(f"Over {ends[-1]} days", "work out", "", f"sum of {amount} where days > {ends[-1]}"))
        at = sheet.columns.index(c)
        sheet.columns[at:at + 1] = [b for b in bands if not any(idkey(b.name) == idkey(x.name) for x in sheet.columns)]
        if not said:
            plan.remarks.append(f"You named no ageing bands, so I used {', '.join(b.name for b in bands)}. Tell me if you want others.")
        return


def _waits(sheet: Sheet) -> None:
    """A difference from a figure that is still to be filled in is a formula that waits for it, not a figure made of something else."""
    open_ = [c for c in sheet.columns if c.how == "leave blank" and not c.rule and not re.search(r"\bref|remark|reason|sign|comment|note|initial|\bby\b", c.name, re.I)]
    figures = [c for c in sheet.columns if c.how != "leave blank"]
    for c in figures:
        if c.how != "work out":
            continue
        for x in open_:
            if re.search(rf"(?<!\w){re.escape(x.name)}(?!\w)", c.rule):
                c.how = "leave blank"
        m = re.fullmatch(r"\s*(.+?)\s+(?:-|–|−|less|minus)\s+(.+?)\s*", c.rule)
        if c.how == "work out" and m and open_ and re.search(r"differ|variance|gap", c.name, re.I):
            one, two = (next((x for x in figures if x.how == "copy" and idkey(part) in (idkey(x.name), idkey(x.source))), None) for part in m.groups())
            if one is not None and two is not None and one.source == two.source:      # the same figure less itself: the plan meant the one that is missing
                c.how, c.rule = "leave blank", f"{one.name} - {open_[-1].name}"
    for c in sheet.columns:                              # "Difference" the plan or the layout left open next to the figure it waits for
        if c.how == "leave blank" and not c.rule and re.search(r"\bdiffer|\bvariance\b", c.name, re.I):
            before = sheet.columns[:sheet.columns.index(c)]
            waited = next((x for x in reversed(before) if x in open_), None)
            known = next((x for x in before if x.how == "copy" and re.search(r"balance|amount|value|book|ledger|quantity", x.name, re.I)), None)
            if waited is not None and known is not None:
                c.rule = f"{known.name} - {waited.name}"


_BAND = re.compile(r"\s*(sum of .+?) (?:where|when|if) (.+)", re.I)


def _band_total(sheet: Sheet) -> None:
    """Sums split into bands get the total they add up to, when the plan has forgotten it."""
    split: dict[str, list[Column]] = {}
    for c in sheet.columns:
        m = _BAND.fullmatch(c.rule) if c.how == "work out" else None
        if m and re.search(r"\d", m.group(2)):
            split.setdefault(m.group(1).casefold(), []).append(c)
    for what, bands in split.items():
        source = bands[0].rule[len("sum of "):len(what)].strip()
        if len(bands) > 2 and not any(c.source == source or re.sub(r"\s+for (?:the|each) .*", "", c.rule).strip().casefold() == what or c.name.casefold().startswith("total") for c in sheet.columns if c not in bands):
            sheet.columns.insert(sheet.columns.index(bands[-1]) + 1, Column(f"Total {source}", "work out", "", f"sum of {source}"))


_TIMES = ((r"lakhs?|lacs?|लाख", 100_000), (r"crores?|cr|करोड़", 10_000_000), (r"thousand|hazaa?r|हज़ार|हजार|k", 1000), (r"years?|yrs?|sal|saal|साल|वर्ष", 365), (r"years?|yrs?|sal|saal|साल|वर्ष", 12), (r"months?|mahine|mahina|maah|महीने|माह", 30))


def _limits_lost(plan: Plan, request: str) -> list[tuple[Ask, str]]:
    """Wishes with a figure in them ("more than 20%") where the figure stands nowhere in the plan: the condition was lost on the way."""
    if not plan.sheets:
        return []
    held = " ".join(x for s in plan.sheets for x in (s.only, s.order, str(s.first or ""), *(f"{c.name} {c.rule} {c.source}" for c in s.columns)))
    known = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", held))}
    looks = {w for look in plan.looks for w in re.findall(r"\d+", look.words)} if any(look.do in ("size", "width", "number") for look in plan.looks) else set()
    out = []
    for a in plan.asks:
        said = re.sub(r"(?<=\d),(?=\d)", "", amounts.in_figures(a.words))
        if looks_said(a.words) or _DAYLIKE.search(said):
            continue
        for m in re.finditer(r"(?<![\w.-])(\d+(?:\.\d+)?)\s*(%|[^\W\d_]+)?", said):
            value, unit = float(m.group(1)), (m.group(2) or "").casefold()
            forms = {value, value + 1, value - 1, value / 100} | {value * k for words, k in _TIMES if re.fullmatch(words, unit)} | ({value * 366, value * 365.25} if unit[:1] in "ysसव" else set())
            if value > 1 and not forms & known and m.group(1) not in looks and not (2000 <= value <= 2035 and f"{value:,.0f}" not in a.words):          # a year
                out.append((a, m.group(0).strip()))
    return out


_MONTH_NAME = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*|जनवरी|फरवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर"
_AS_ON = re.compile(rf"\b(?:as (?:on|at|of)|up ?to|till|until|ending|ended(?: on)?)\s+(?:the )?\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH_NAME})\S*(?:\s+\d{{2,4}})?|\b\d{{1,2}}(?:st|nd|rd|th)?\s+(?:{_MONTH_NAME})\S*(?:\s+\d{{2,4}})?\s+(?:tak|ko|ki|तक|को|की)(?!\w)", re.I)      # the day everything is counted to
_DAYLIKE = re.compile(rf"\d{{1,2}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}|\bfy\b|\b\d{{4}}-\d{{2}}\b|{_AS_ON.pattern}", re.I)


_MOVED = re.compile(r"\bmov(?:ed|ements?|ing|es)\b|\bchang(?:e|ed|es|ing)\b|\bdiffer\w*|\bvar(?:iances?|iations?|ied|ies|y)\b|\bfluctuat\w*|\bdeviat\w*", re.I)
_ONE_WAY = re.compile(r"\bincreas\w*|\bdecreas\w*|\brose\b|\brisen?\b|\bfell\b|\bfallen\b|\bup\b(?! to)|\bdown\b|\bgrew\b|\bgrown?\b|\bgrowth\b|\bdrop\w*|\breduc\w*|\bjump\w*|\bbadh\w*|\bgh?at[aei]\w*|बढ़|घट", re.I)


def _both_ways(sheet: Sheet, plan: Plan) -> None:
    """"Moved by more than 20%" is a rise or a fall. A condition on the rise only would leave half of the answer out."""
    if not any(_MOVED.search(f"{a.means} {a.words}") and not _ONE_WAY.search(f"{a.means} {a.words}") for a in plan.asks):
        return

    def wide(rule: str) -> str:
        m = re.fullmatch(r"\s*([^<>=]*?)\s*(>=?|\bis more than\b|\bmore than\b|\babove\b)\s*(\d+(?:\.\d+)?)\s*(%?)\s*", rule, re.I)
        if not m or not re.search(r"%|chang|differ|varia|mov|gap", m.group(1), re.I) or re.search(r"\babs(?:olute)?\b", m.group(1), re.I):
            return rule
        equal = "=" if m.group(2) == ">=" else ""
        return f"{m.group(1)} >{equal} {m.group(3)}{m.group(4)} or {m.group(1)} <{equal} -{m.group(3)}{m.group(4)}"
    sheet.only = wide(sheet.only)
    for c in sheet.columns:
        if c.how == "work out":
            c.rule = wide(c.rule)


def _base_shown(sheet: Sheet, frames: Sequence[Frame]) -> None:
    """A change or a difference stands beside the figures it is made of, or nobody can follow it."""
    figures = {c for f in frames if f.name in sheet.tables or not sheet.tables for c, kind in f.kinds.items() if kind == "number"}
    for c in list(sheet.columns):
        if c.how != "work out" or re.search(r"\b(?:sum|total|count|number|average|highest|lowest|maximum|minimum|largest|smallest) of\b", c.rule, re.I):
            continue
        used = [k for k in sorted(figures, key=lambda k: c.rule.find(k)) if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule)]
        absent = [k for k in used if not any(x.source == k or idkey(x.name) == idkey(k) for x in sheet.columns)]
        if len(used) < 2 or len(absent) > 3:
            continue
        for k in absent:
            sheet.columns.insert(sheet.columns.index(c), Column(k, "copy", k, ""))


def listed(text: str) -> list[str]:
    """The items of a list in a sentence: "opening, drawn, repaid and closing" is four."""
    return [x.strip() for x in re.split(r"\s*,\s*(?:and\b|aur\b)?\s*|\s+(?:and|aur|और)\s+", text) if x.strip()] if "," in text else [text]


_NAMED_MONTHS = {m[:3]: m for m in ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")}
_MONTH = re.compile(r"\b(" + "|".join(sorted([*_NAMED_MONTHS, *_NAMED_MONTHS.values(), "sept"], key=len, reverse=True)) + r")\b", re.I)


def _whole_series(sheet: Sheet, plan: Plan, frames: Sequence[Frame]) -> None:
    """Columns for April and May where the table holds twelve months and the user named none of them were only the beginning of the
    series; the same for the classes of a column. The rest is put in."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None:
        return
    typed = plan.request.casefold()
    dated = {c: sorted({(d.year, d.month) for d in f.df[c].dropna()}) for c, kind in f.kinds.items() if kind == "date"}
    classes = {c: list(dict.fromkeys(str(v).strip() for v in f.df[c].dropna())) for c, kind in f.kinds.items() if kind == "text"}
    series: dict[tuple[str, str], list[tuple[Column, str]]] = {}
    for c in sheet.columns:
        if c.how != "work out":
            continue
        for column in dated:
            if column in c.rule and (m := _MONTH.search(c.rule.replace(column, " "))):
                series.setdefault((column, _MONTH.sub("#", re.sub(r"\b20\d\d\b", "", c.rule)).casefold()), []).append((c, m.group(1).casefold()[:3]))
        for column, held in classes.items():
            if 1 < len(held) <= 12 and column in c.rule and (v := next((v for v in sorted(held, key=len, reverse=True) if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", c.rule.replace(column, " ", 1), re.I)), "")):
                series.setdefault((column, re.sub(rf"(?<!\w){re.escape(v)}(?!\w)", "#", c.rule, flags=re.I).casefold()), []).append((c, v))
    for (column, _), some in series.items():
        first, mark = some[0]
        if len(some) < 2 or any(re.search(rf"(?<!\w){re.escape(v)}", typed, re.I) for _, v in some) and column in classes or column in dated and _MONTH.search(typed):
            continue
        if column in dated:
            months = dated[column]
            twice = len({m for _, m in months}) < len(months)
            if len(months) <= len(some) or len(months) > 15:
                continue
            new = [(f"{pd.Timestamp(y, m, 1):{'%b %Y' if twice else '%b'}}", f"{column} >= {y}-{m:02}-01 and {column} <= {(pd.Timestamp(y, m, 1) + pd.offsets.MonthEnd(0)):%Y-%m-%d}") for y, m in months]
            head = re.split(r"\s+(?:where|when|if|for rows|in|with)\b", first.rule)[0]
            columns = [Column(name, "work out", "", f"{head} where {test}") for name, test in new]
        else:
            held = classes[column]
            if len(held) <= len(some):
                continue
            columns = [next((c for c, x in some if x == v), None) or Column(re.sub(rf"(?<!\w){re.escape(mark)}(?!\w)", v, first.name, flags=re.I) if mark.casefold() in first.name.casefold() else v, "work out", "",
                                                                           re.sub(rf"(?<!\w){re.escape(mark)}(?!\w)", v, first.rule, flags=re.I)) for v in held]
        at = sheet.columns.index(first)
        gone = {id(c) for c, _ in some}
        sheet.columns = [c for c in sheet.columns[:at] if id(c) not in gone] + columns + [c for c in sheet.columns[at:] if id(c) not in gone]
        return


_ACROSS = re.compile(r"((?:(?:[^\W\d_]|[\u0900-\u0963])+ ){1,4}?)(?:(?:should |to |ko |को )?(?:run(?:ning)? |going |go |put |spread )?(?:across\b|along the top|on top\b|at the top|as (?:the |separate )?columns?\b|in (?:the |separate )?columns?\b|(?:alag |separate )?columns? (?:me|mein|main)\b|column[- ]?wise|(?:अलग )?कॉलम में))"
                     r"|\b(?:a|one|separate|alag) columns? (?:for|per|of) (?:each |every |the )?((?:(?:[^\W\d_]|[\u0900-\u0963])+ ?){1,3})", re.I)


def _across(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """"Cost heads across the top": a column for every cost head, a row for each of the other names, the amounts in the cells."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or len(sheet.tables) != 1:
        return
    phrases = [_bare(m.group(1) or m.group(2) or "") for m in _ACROSS.finditer(request)]
    held = {k: list(dict.fromkeys(str(v).strip() for v in f.df[k].dropna())) for k, kind in f.kinds.items() if kind == "text"}

    def alike(a: str, b: str) -> bool:                   # "heads" and "head"
        short = min(len(a), len(b), 5)
        return short > 2 and a[:short] == b[:short] and abs(len(a) - len(b)) <= 2
    of = next((k for k in sorted(held, key=lambda k: -len(k)) if 1 < len(held[k]) <= 24 and any(p and all(any(alike(w, x) for x in p) for w in _bare(k)) for p in phrases)), "")
    if not of or sum(any(re.search(rf"(?<!\w){re.escape(v)}(?!\w)", f"{c.name} {c.rule}", re.I) for c in sheet.columns) for v in held[of]) > 1:
        return
    figures = [k for k, kind in f.kinds.items() if kind == "number" and not _RATE.search(k)]
    used = [k for k in figures if any(c.source == k or re.search(rf"(?<!\w){re.escape(k)}(?!\w)", c.rule) for c in sheet.columns)] or figures
    down = [c for c in sheet.columns if c.how == "copy" and c.source != of and f.kinds.get(c.source) == "text"]
    spoken = [c for c in down if any(alike(w, x) for w in _bare(c.source) for x in _bare(request))] or down[:1]
    if len(used) != 1 or not spoken or any("'" in v for v in held[of]):
        return
    sheet.each_row = "each " + " and ".join(c.source for c in spoken)
    sheet.columns = [*spoken, *(Column(v, "work out", "", f"sum of {used[0]} where {of} = '{v}'") for v in held[of]), Column("Total", "work out", "", f"sum of {used[0]}")]


_WRONG_ONES = re.compile(r"\b(?:wrong|incorrect|mismatch\w*|differing|unequal|galat|faulty)\b|\b(?:do|does|did)(?: not|n't) (?:match|agree|tally|tie)\b|\bnot (?:matching|agreeing|tallying)\b|\b(?:fark|farak|farq|antar)\b[^.;\n]{0,12}\b(?:hai|ho|aaya|wal[aei])\b|गलत|ग़लत|(?:फर्क|फ़र्क|अंतर) (?:है|हो|वाल)", re.I)
_LISTS = re.compile(r"\b(?:list|only|show|give|which|who|sirf|kaun\w*|kin\w*|jin\w*|batao|dikhao|nikalo)\b|सूची|सिर्फ|केवल|कौन|किन|जिन|दिखा|बता", re.I)
_MARKS = re.compile(r"\b(?:mark|flag|tick|highlight|indicate)\w*\b", re.I)


def _only_wrong(sheet: Sheet, request: str, plan: Plan) -> None:
    """"List the wrong ones with the difference": the rows without a difference are left out."""
    gaps_ = [c for c in sheet.columns if c.how == "work out" and re.search(r"\bdiffer\w*|\bvariance|\bshort\w*|\bexcess|\bgap\b|mismatch", c.name, re.I) and re.fullmatch(r"[^<>=]+? (?:-|–|minus|less) [^<>=]+", c.rule.strip())]
    said = _WRONG_ONES.search(request)
    if len(gaps_) != 1 or sheet.only or sheet.first or said is None or not _LISTS.search(request) or _MARKS.search(request):
        return
    rough = any(c.how == "work out" and re.search(r"[*/%]", c.rule) and c.name in gaps_[0].rule for c in sheet.columns) or bool(re.search(r"[*/%]", gaps_[0].rule))
    limit = "1" if rough else "0"                        # a product is seldom a whole rupee
    sheet.only = f"{gaps_[0].name} > {limit} or {gaps_[0].name} < {'-' if rough else ''}{limit}"
    if rough:
        plan.remarks.append(f"“{sheet.name}” leaves out differences of up to 1.00, which come from rounding.")


_RANK_WORDS = re.compile(rf"(?:\b(?:highest|largest|biggest|greatest|most|lowest|smallest|least|sabse (?:zyada|jyada|adhik|bad[aei]|kam|chhot[aei]))|सबसे (?:ज़्यादा|ज्यादा|अधिक|बड़[ािीे]+|कम|छोट[ािीे]+))\s+(?:paid\s+)?({wording.LETTER}+(?: {wording.LETTER}+)?)", re.I)


def _ranked_by(sheet: Sheet, request: str, frames: Sequence[Frame], plan: Plan | None = None) -> None:
    """"The three with the highest salary" are ranked by what they are paid, not by another column that stands beside it."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    said = _RANK_WORDS.search(unicodedata.normalize("NFC", request))
    if f is None or not sheet.first or said is None:
        return
    spoken = {checker._stem(x) for w in wording.split(said.group(1)) if w not in _LITTLE for x in corrections.in_english(w).split()}

    def alike(name: str) -> int:
        return sum(checker._held(w, {checker._stem(x) for x in wording.split(name)}) for w in spoken)
    by = next((c for c in sorted(sheet.columns, key=lambda c: -len(c.name)) if c.name and re.match(rf"{re.escape(c.name)}(?!\w)", sheet.order, re.I)), None)
    now = alike(f"{by.name} {by.source}") if by is not None else 0
    others = [c for c in sheet.columns if c is not by and c.how == "copy" and f.kinds.get(c.source) == "number" and alike(c.source) > now]
    if by is None or by.how != "copy" or len(others) != 1:
        return
    sheet.order = sheet.order.replace(by.name, others[0].name, 1)
    for a in plan.asks if plan is not None else ():      # what the model took the wish for was the same slip
        a.means = re.sub(rf"(?<!\w){re.escape(by.name)}(?!\w)", others[0].name, a.means)
    sheet.name = re.sub(rf"(?<!\w){re.escape(by.name)}(?!\w)", others[0].name, sheet.name)
    if not set(wording.split(by.source)) & set(wording.split(request)):
        sheet.columns.remove(by)


_BAND_DAYS = re.compile(r"\b(?:the )?(?:number of )?days\b(?: \w+){0,3}?\s*(?:[<>]|between|more|less|over|above|up to)", re.I)
_OWED = re.compile(r"\b(?:unpaid|outstanding|balance|pending|baa?k[iy]a?|un(?:received|collected|settled|recovered)|still (?:due|owed)|owed|overdue|receivables?|dues?)\b|बाकी|बकाया|शेष", re.I)
_SETTLED = re.compile(r"\b(?:received|paid|collected|settled|recovered|receipts?|adjusted)\b", re.I)


def _touching(sheet: Sheet) -> None:
    """Bands of days that follow on one another leave no day out and take none twice: "0-60, 61-120, 180 or more" starts with everything
    up to 60 days, what is not yet due among it, and the last band begins the day after the one before it ends."""
    groups: dict[str, list[tuple[float, float, Column, str]]] = {}
    for c in sheet.columns:
        m = re.fullmatch(r"\s*(.+?) (where|when|if) (.+)", c.rule, re.I) if c.how == "work out" else None
        if m and re.search(r"\bdays\b", m[3], re.I) and (span := rules.day_range(m[3])):
            groups.setdefault(m[1].casefold(), []).append((*span, c, f"{m[1]} {m[2]}"))
    for bands in groups.values():
        bands.sort(key=lambda b: (b[0], b[1]))
        if len(bands) < 2 or not all(b[0] in (a[1], a[1] + 1) for a, b in zip(bands, bands[1:])):
            continue
        before = float("-inf")
        for n, (low, high, c, what) in enumerate(bands):
            low = (float("-inf") if low in (0, 1) else low) if n == 0 else before + 1
            tests = ([f"days > {low - 1:.0f}"] if low > float("-inf") else []) + ([f"days <= {high:.0f}"] if high < float("inf") else [])
            if tests:
                c.rule = f"{what} {' and '.join(tests)}"
            before = high


def _own_bands(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """The columns of an ageing hold what is owed, by days and by nothing else, and no labels that belong to single entries stand beside them."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    bands = [(c, m) for c in sheet.columns if c.how == "work out" and (m := _BAND.fullmatch(c.rule)) and _BAND_DAYS.search(m.group(2))]
    if f is None or len(bands) < 2 or not rules.adds_up(sheet, f):
        return
    figures = [k for k, kind in f.kinds.items() if kind == "number"]
    dates = [k for k, kind in f.kinds.items() if kind == "date"]
    paid = next((k for k in figures if _SETTLED.search(k)), "")
    open_ = next((k for k in figures if k != paid and re.search(r"balance|outstanding|unpaid|pending|\bdue\b", k, re.I)), "")
    whole = {m.group(1)[len("sum of "):].strip(" ()") for _, m in bands}
    owed = len(whole) == 1 and _OWED.search(request) and (one := next(iter(whole))) in figures and one not in (paid, open_) and (open_ or paid)
    now = (open_ or f"({one} - {paid})") if owed else ""
    for c, m in bands:
        parts = re.split(r"\s+and\s+(?=(?:the )?(?:number of )?days\b)|(?<=\d)\s+and\s+(?!\d)", m.group(2))
        by_days = [p.strip() for p in parts if re.match(r"(?:the )?(?:number of )?days\b", p.strip(), re.I)]
        rest = [p for p in parts if p.strip() not in by_days]
        if by_days and all(any(k in p for k in [*dates, *([paid] if owed and paid else [])]) for p in rest):
            c.rule = f"{f'sum of {now}' if now else m.group(1)} where {' and '.join(by_days)}"
    for c in list(sheet.columns):
        if any(c is b for b, _ in bands) or c.how != "work out":
            continue
        if re.match(r"\s*if\b", c.rule, re.I) and re.search(r"\bdays\b|\bperiod_end\b", c.rule) and re.search(r"['\"]", c.rule):
            sheet.columns.remove(c)
        elif now and re.fullmatch(rf"sum of {re.escape(one)}(?: for .+)?", c.rule.strip(), re.I):
            c.rule = f"sum of {now}"
            c.name = "Total unpaid" if re.match(r"total\b", c.name, re.I) else c.name


def _each_beside(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """"The totals of net amount and GST" are two figures. When only the two added up stand in the plan, each comes beside them. And a condition
    that says no more than "in the month" is the grouping over again, no condition."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None:
        return
    if re.fullmatch(r"(?:.+? )?(?:is |falls? |lies )?(?:in|within|of|for) (?:the|that|each|every|this|same) (?:month|quarter|year|week|day|group)", sheet.only.strip(), re.I):
        sheet.only = ""
    figures = {idkey(k): k for k, kind in f.kinds.items() if kind == "number"}
    for c in list(sheet.columns):
        m = re.fullmatch(r"\s*(?:the )?(?:sum|total) of \(?([^()+*/<>=]+?) \+ (?:(?:the )?(?:sum|total) of )?([^()+*/<>=]+?)\)?(?:\s+(?:for|per|of|in) (?:the|each|every) [\w ]+)?\s*", c.rule, re.I) if c.how == "work out" else None
        both = [figures.get(idkey(x)) for x in m.groups()] if m else []
        if len(both) != 2 or not all(both) or any(k in f"{x.source} {x.rule}" for x in sheet.columns if x is not c for k in both if k) or re.search(r"\+|\b(?:plus|combined|together|milakar|jodkar)\b|मिलाकर|जोड़कर", request, re.I):
            continue
        at = sheet.columns.index(c)
        sheet.columns[at:at] = [Column(str(k), "work out", "", f"sum of {k}") for k in both]


_WITHOUT = re.compile(r"\b(?:no|not|without|exclud\w*|except\w*|leav\w+ out|omit\w*|skip\w*|ignor\w*|drop|bina|chh?od\w*|nahi\w*|nhi)\b|नहीं|बिना|छोड़|मत", re.I)


def _met_by_rows(plan: Plan, words: str, frames: Sequence[Frame], ends: Any) -> bool:
    """Whether a wish about which classes stand in the table ("no income or expenses", "only assets and equity") is fulfilled by the rows that are taken."""
    for sheet in plan.sheets:
        f = next((f for f in frames if f.name in sheet.tables), None)
        rows = rules.rows_met(sheet.only, f, ends, plan.request) if f is not None and sheet.only and len(sheet.tables) == 1 else None
        if f is None or not rows:
            continue
        for k, kind in f.kinds.items():
            held = {str(v).strip() for v in f.df[k].dropna()} if kind == "text" else set()
            if not 1 < len(held) <= 40:
                continue
            said = {v for v in held if set(wording.split(v)) and all(any(checker._held(w, {checker._stem(x)}) for x in wording.split(words)) for w in wording.split(v))}
            kept = {str(v).strip() for v in f.df[k].iloc[rows].dropna()}
            other = [w for w in wording.split(words) if len(w) > 2 and w not in _LITTLE and not _WITHOUT.fullmatch(w) and not any(checker._held(w, {checker._stem(x) for x in wording.split(v)}) for v in said)]
            if said and not other and (not said & kept if _WITHOUT.search(words) else said == kept):
                return True
    return False


def _as_one(sheet: Sheet, shown: Sequence[Frame]) -> None:
    """"Value from Table 2" and "Value from Table 3", two sheets with the same headings: sums out of the one table of both, by the name of the sheet."""
    used = [f for f in shown if f.name in sheet.tables]
    whole = next((w for w in shown if "_source" in w.df and len(used) > 1 and all(f.source in set(w.df["_source"]) for f in used)), None)
    if whole is None:
        return
    for c in sheet.columns:
        if c.how != "work out":
            continue
        for f in used:
            m = re.fullmatch(rf"(?:(?:the )?(?:sum|total) of )?(?:the )?(.+?) (?:from|in|of) (?:Table {shown.index(f) + 1}|{re.escape(f.name)}|{re.escape(f.source.split(' › ')[-1])})(?:\W+(?:sheet|table))?(?: (?:where|for|per) (?P<rest>.+))?", c.rule.strip(), re.I)
            if m and (column := next((k for k, kind in f.kinds.items() if kind == "number" and idkey(k) == idkey(m.group(1))), "")):
                rest = m["rest"] or ""
                rest = "" if re.search(r"\bcurrent\b|\bthis\b|\bsame\b|\beach\b|\bthe\b", rest, re.I) else rest
                c.rule = f"sum of {column} where Sheet = {f.source.split(' › ')[-1]}" + (f" and {rest}" if rest else "")
    sheet.tables = [whole.name]


def _not_done(sheet: Sheet, plan: Plan, frames: Sequence[Frame]) -> None:
    """"Not deposited yet", "nobody approved": the rows whose cell under "Deposited On", "Approved By" is empty."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or sheet.only or sheet.first:
        return
    empty = [c for c in f.kinds if 0 < len(blanks.lacking(f, c)) < len(f.df)]
    for a in plan.asks:
        if not _NOT_THERE.search(f"{a.words} {a.means}") or re.search(r"\d\s*%|[<>]", a.means):
            continue
        said = {checker._stem(w) for w in _bare(a.means)} - _LITTLE
        meant = [c for c in empty if {checker._stem(w) for w in _bare(c)} - _LITTLE & said]
        if len(meant) == 1:
            sheet.only = blanks.without(f, meant[0])
            return


def _tables_used(sheet: Sheet, frames: Sequence[Frame]) -> None:
    """A second table of which the sheet takes nothing is not one of its tables."""
    used = [f for f in frames if f.name in sheet.tables]
    if len(used) != 2:
        return
    text = " ".join([sheet.only, sheet.each_row, *(f"{c.source} {c.rule}" for c in sheet.columns)])
    if re.search(r"\btables?\b|\bother\b|\bfiles?\b|\bsheets?\b|\bmatch\w*\b|\bfound\b|\bboth\b", text, re.I) or any(len(f.name) > 3 and f.name in text for f in used):
        return
    needs = [{c for c in f.kinds if re.search(rf"(?<!\w){re.escape(c)}(?!\w)", text, re.I)} for f in used]
    for n, m in ((0, 1), (1, 0)):
        if needs[m] <= needs[n] and needs[n] - needs[m]:
            sheet.tables = [used[n].name]
            return


_RATE = re.compile(r"\brates?\b|\bprice\b|\bmrp\b|%|\bper\b|\bunit (?:cost|value)\b|\bpercent", re.I)


def _entry_by_entry(sheet: Sheet, frames: Sequence[Frame], request: str) -> None:
    """Rates cannot be added up, and the value of a group is no product of two sums: quantity times rate is worked out for every entry and
    then added up. The columns that only led there go, unless the user speaks of them."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or not rules.adds_up(sheet, f):
        return
    figures = [k for k, kind in f.kinds.items() if kind == "number"]

    def stands_for(name: str) -> str:
        """The column of the file behind a name in a rule."""
        name = re.sub(r"^(?:the )?(?:sum|total) of (?:the )?", "", name.strip(" ()"), flags=re.I)
        own = next((c for c in sheet.columns if idkey(c.name) == idkey(name)), None)
        if own is not None and own.how == "work out" and not re.search(r"[*/+]", own.rule):
            name = re.sub(r"^(?:the )?(?:sum|total) of (?:the )?|\s+(?:for|per|of|in) (?:the|each|every) .*$", "", own.rule, flags=re.I)
        elif own is not None and own.how == "copy":
            name = own.source
        return next((k for k in figures if idkey(k) == idkey(name)), "")
    done = set()
    for c in sheet.columns:
        sides = re.split(r"\s*[*×]\s*", re.sub(r"\s+(?:for|per|of|in) (?:the|each|every) .*$", "", c.rule, flags=re.I)) if c.how == "work out" else []
        parts = [stands_for(x) for x in sides]
        if len(parts) == 2 and all(parts) and sum(bool(_RATE.search(p)) for p in parts) == 1:
            c.rule = f"sum of {parts[0]} * {parts[1]}"
            done |= set(parts)
    if done:
        said = set(_bare(request))
        known: set[str] = set()
        for c in list(sheet.columns):
            of = stands_for(c.name) if c.how != "leave blank" and not re.search(r"[*/+]", c.rule) else ""
            if of in done and (_RATE.search(of) or of in known) and not set(_bare(of)) & said:
                sheet.columns.remove(c)
            known.add(of)


def _still_to_run(sheet: Sheet, request: str, frames: Sequence[Frame], ends: Any) -> None:
    """What is prepaid at a day belongs to the days after it: "the day - End Date" the other way round is nil for all that is still running."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or not _UNEXPIRED.search(f"{request} {sheet.name}"):
        return
    for c in sheet.columns:
        if c.how != "work out" or not _UNEXPIRED.search(f"{c.name} {sheet.name}"):
            continue
        for later in (k for k, kind in f.kinds.items() if kind == "date"):
            c.rule = re.sub(rf"((?:period|year)[_ ]end|{rules.DATE})\s*-\s*({re.escape(later)})(?!\w)", lambda m: f"{later} - {m.group(1)}", c.rule, flags=re.I)


_UNEXPIRED = re.compile(r"\b(?:pre-?paid|un-?expired|unearned|paid in advance)\b|प्रीपेड|पूर्वदत्त", re.I)


def _answering(sheet: Sheet, request: str) -> None:
    """"Check it on every bill and list the ones where it does not agree": a column answers yes or no, and the list holds the rows with the answer meant."""
    tests = [c for c in sheet.columns if c.how == "work out" and re.search(r"\bif\b", c.rule, re.I) and re.search(r"\byes\b", c.rule, re.I) and re.search(r"\bno\b", c.rule, re.I)]
    some = _SOME.search(request)
    if len(tests) != 1 or sheet.only or sheet.first or some is None:
        return
    rule = tests[0].rule
    wish = request[some.start():]
    differs = bool(_NOT_THERE.search(wish) or re.search(r"n't\b|\b(?:differ\w*|wrong|mismatch\w*|incorrect|galat|alag|fark|farak)\b|गलत|अलग|फ़र्क|फर्क", wish, re.I))
    agrees = bool(re.search(r"(?<![<>!=])==?(?!=)|\b(?:equals?|same|agrees?|match\w*)\b", rule, re.I)) and not re.search(r"!=|<>|\bnot\b", rule, re.I)
    yes_first = re.search(r"\byes\b.*\bno\b", rule, re.I) is not None
    good = "Yes" if yes_first else "No"                  # the answer when the condition of the rule holds
    other = "No" if yes_first else "Yes"
    sheet.only = f"{tests[0].name} is {other if differs and agrees else good}"


def _two_sides(sheet: Sheet) -> None:
    """Debit and credit are two sides of the same balance: "max(0, this year)" goes with "max(0, -this year)", never with last year's."""
    sides = {name: c for c in sheet.columns for name in ("debit", "credit") if c.how == "work out" and re.search(rf"\b{name}s?\b", c.name, re.I)}
    one = {name: re.fullmatch(r"\s*(?:max\s*\(\s*0\s*,\s*(-?)\s*(.+?)\s*\)|max\s*\(\s*(-?)\s*(.+?)\s*,\s*0\s*\))\s*", c.rule, re.I) for name, c in sides.items()}
    if len(one) == 2 and all(one.values()):
        base = {name: (m[2] or m[4]) for name, m in one.items() if m}
        if not any(m and (m[1] or m[3]) for m in one.values()):
            sides["credit"].rule = f"max(0, -{base['debit']})"


def _only_late(sheet: Sheet, request: str) -> None:
    """"Which of them are late, and by how many days" lists the late ones, not all with the days they were early."""
    days = [c for c in sheet.columns if c.how == "work out" and _LATE.search(c.name) and re.search(r" - |\bdays\b", c.rule) and not re.search(r"[<>]|\bif\b", c.rule)]
    if len(days) == 1 and not sheet.only and not sheet.first and _LATE.search(request) and not re.search(r"\b(?:all|every|each|har|sab|sabhi)\b|हर|सभी", request, re.I):
        sheet.only = f"{days[0].name} > 0"


_LATE = re.compile(r"\b(?:late|delay\w*|over ?due|der[ie]?|vilamb)\b|देर|विलंब", re.I)


# "bills whose money is still to come": those with something left to pay, not all bills with their balance
_STILL_OWED = re.compile(r"\b(?:which|whose|that|where|who|jin\w*|jis\w*|jo|kin\w*|kis\w*|kaun\w*)\b[^.;\n]{0,45}?(?:\b(?:baa?ki|unpaid|outstanding|pending|un(?:settled|collected|recovered)|still (?:due|owed|open|to be (?:paid|received|collected)))\b|\bnot (?:yet |been |fully )*(?:paid|received|settled|collected)\b)"
                         r"|\b(?:unpaid|outstanding|unsettled|uncollected) (?:bills?|invoices?|dues|items?|entries)\b|(?:जिन|किन|जिस|जो|कौन)[^।.;\n]{0,45}?(?:बाकी|बकाया)", re.I)
_LEFT_OVER = re.compile(r"\b(?:remaining|balance|outstanding|unpaid|pending|due|baa?ki|left|still)\b|बाकी|बकाया|शेष", re.I)
_ALL_OF_THEM = re.compile(r"\b(?:all|every|each|har|sab|sabhi|sabka)\b|हर|सभी", re.I)


def _still_owed(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """The list of what is still owed has no line with nothing owed on it."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or sheet.first or not _STILL_OWED.search(request) or _ALL_OF_THEM.search(request) or rules.adds_up(sheet, f):
        return
    left = [c for c in sheet.columns if _LEFT_OVER.search(c.name) and (c.how == "work out" and re.search(r" - |\bless\b|\bminus\b", c.rule) and "date" not in {f.kinds.get(k) for k in f.kinds if k in c.rule}
                                                                       or c.how == "copy" and f.kinds.get(c.source) == "number")]
    if len(left) != 1:
        return
    what = left[0].rule if left[0].how == "work out" else left[0].source
    parts = [p.strip() for p in re.split(r"\s+and\s+", sheet.only)] if sheet.only and not re.search(r"\s+or\s+", sheet.only) else [sheet.only]
    names = [k for k in f.kinds if f.kinds[k] == "number" and k in what]
    if not any(left[0].name in p or names and all(k in p for k in names) for p in parts):
        sheet.only = " and ".join([*(p for p in parts if p), f"{what} > 0"])


_YEAR_SAID = (("next", re.compile(r"\b(?:next|coming|following|ag[la]*[ei]\w*|aane ?wal[ei]) (?:financial |fiscal |accounting |fin\.? )?(?:year|fy|saal|sal|varsh)\b|अगले (?:वित्त(?:ीय)? )?(?:साल|वर्ष)", re.I)),
              ("last", re.compile(r"\b(?:last|previous|prior|pichh?l[ei]) (?:financial |fiscal |accounting |fin\.? )?(?:year|fy|saal|sal|varsh)\b|पिछले (?:वित्त(?:ीय)? )?(?:साल|वर्ष)", re.I)))
_ON_A_DAY = re.compile(r"\b(?:matur\w*|expir\w*|due|fall\w*|renew\w*|start\w*|begin\w*|end\w*|paid|made|bought|purchased|booked|dated|issued|closed?|khatm|pak\w*|poor[ie])\b|परिपक्व|समाप्त|पूरी", re.I)


def _year_said(sheet: Sheet, request: str, frames: Sequence[Frame], ends: Any) -> None:
    """"Which mature in the next financial year": the year after the period end, whatever days the model wrote down for it."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    said = [n for n, pattern in _YEAR_SAID if pattern.search(request)]
    if f is None or ends is None or len(said) != 1 or not _ON_A_DAY.search(request) or re.search(r"\b(?:compar\w*|against|versus|vs|both|dono)\b|दोनों", request, re.I):
        return
    parts = [p.strip() for p in re.split(r"\s+and\s+", re.sub(r"(\bbetween\b[^<>=]+?) and ", r"\1 & ", sheet.only))] if sheet.only and not re.search(r"\s+or\s+", sheet.only) else []
    days = [k for k, kind in f.kinds.items() if kind == "date"]
    named = {k for k in days for p in parts if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", p)}
    if len(named) != 1:
        return
    of, end, step = named.pop(), pd.Timestamp(ends), pd.DateOffset(years=1)
    first, last = (end + pd.DateOffset(days=1), end + step) if said[0] == "next" else (end - step - step + pd.DateOffset(days=1), end - step)
    rest = [p for p in parts if not re.search(rf"(?<!\w){re.escape(of)}(?!\w)", p)]
    sheet.only = " and ".join([*rest, f"{of} >= {first:%d-%m-%Y}", f"{of} <= {last:%d-%m-%Y}"])


_BY_TIME = re.compile(r"\b(earliest|oldest|soonest|latest|newest|most recent)\b(?: \w+){0,2} (?:first|on top|at the top|up ?front)\b|\b(?:sabse )?(pehle|pahle|purana|purane|puraana|naya|naye) (?:wala |wale |wali )?(?:upar|sabse upar|pehle)\b|(?:सबसे )?(पहले|पुराना|पुराने|नया|नए) (?:वाला |वाले |वाली )?(?:ऊपर|सबसे ऊपर|पहले)", re.I)


def _in_time_order(sheet: Sheet, request: str, frames: Sequence[Frame]) -> None:
    """"The earliest first" puts the rows in the order of the day the question is about, and that day is shown."""
    f = next((f for f in frames if f.name in sheet.tables), None)
    said = _BY_TIME.search(request)
    if f is None or said is None or sheet.first or rules.adds_up(sheet, f):
        return
    days = [k for k, kind in f.kinds.items() if kind == "date"]
    tested = [k for k in days if re.search(rf"(?<!\w){re.escape(k)}(?!\w)", sheet.only)]
    shown = [c.source for c in sheet.columns if c.how == "copy" and c.source in days]
    of = (tested or shown or days)[0] if len(tested or shown or days) == 1 else ""
    if not of:
        return
    if of not in shown:
        sheet.columns.insert(next((n + 1 for n, c in reversed(list(enumerate(sheet.columns))) if c.how == "copy" and f.kinds.get(c.source) in ("text", "id")), 0), Column(of, "copy", of))
    name = next(c.name for c in sheet.columns if c.how == "copy" and c.source == of)
    late = re.search(r"latest|newest|recent|nay[ae]|नया|नए", said.group(), re.I)
    sheet.order = f"{name} {'descending' if late else 'ascending'}"


def _says_which(sheet: Sheet, plan: Plan, frames: Sequence[Frame]) -> None:
    """A list of entries in which no column tells one entry from another gets the number or the name the entries bear in the file."""
    from audit_agent.genesis.evidence import naming_column
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or len(sheet.tables) != 1 or len(f.df) < 3 or not sheet.only or rules.adds_up(sheet, f) or rules._keys(sheet, f) or any(len(listed(a.means)) >= 4 for a in plan.asks):
        return
    words = [c.source for c in sheet.columns if c.how == "copy" and f.kinds.get(c.source) in ("text", "id")]
    if any(f.df[k].nunique() == len(f.df) for k in words):
        return
    own = next((k for k, kind in f.kinds.items() if kind in ("text", "id") and f.df[k].nunique() == len(f.df)), "") or ("" if words else naming_column(f))
    add = [own] if own else []
    if not words:                                        # nor whose they are
        add += [k for k, kind in f.kinds.items() if kind == "text" and k != own and rules._PARTY.search(k) and f.df[k].nunique() > 1][:1]
    for n, k in enumerate(add):
        sheet.columns.insert(n, Column(k, "copy", k))


def _finer(sheet: Sheet, frames: Sequence[Frame], ends: Any) -> None:
    """A schedule of the expenses alone has a line for every ledger: when all rows that are left bear the same name, the next finer name is taken."""
    from audit_agent.genesis.evidence import naming_column
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None or not sheet.only or not re.search(r"account|ledger|item|line|each|head", f"{sheet.each_row} {sheet.name} {sheet.columns[0].name if sheet.columns else ''}", re.I):
        return
    met = rules.rows_met(sheet.only, f, ends, "")
    name = next((c for c in sheet.columns if c.how == "copy" and f.kinds.get(c.source) in ("text", "id")), None)
    finer = naming_column(f)
    if not met or len(met) < 2 or name is None or not finer or finer == name.source or any(c.source == finer for c in sheet.columns):
        return
    if f.df[name.source].iloc[met].nunique() == 1 and f.df[finer].iloc[met].nunique() > 1:
        name.source, sheet.each_row = finer, f"each {finer}"


_TWICE = re.compile(r"\b(?:twice|duplicat\w*|(?:do|2) baa?r|two times|repeat(?:ed|s)?|double entr\w+|dobara)\b|दो बार|दोहरा|दोबारा", re.I)
_A_MONTH = re.compile(r"months?|mahin[ea]?|maah|महीन[ेा]|माह", re.I)
# "list the ones where it does not": some of the rows, not all of them
_SOME = re.compile(r"\b(?:the ones|those|only the|only those|which ones) (?:\w+ ){0,3}?(?:that|which|where|who|whose|with|not|over|above|below|under)\b|\bwhere it (?:does|is|has)(?: not|n't)\b|\b(?:which|kaun\w*|kin|jin|jinka|jinki|jinke|jinme\w*)\b(?=.{0,60}\b(?:late|der[ie]?|overdue|exceed\w*|over|above|below|under|before|after|not|nahi|nhi|zyada|kam|more|less|pending|unpaid|short|missing|wrong|differ\w*|galat|far?a?k|alag)\b)|(?:जिन|किन|कौन)\S*(?=.{0,60}(?:देर|नहीं|ज़्यादा|ज्यादा|कम|गलत|बाकी|फर्क|फ़र्क|अलग))", re.I)
_NOT_THERE = re.compile(r"\b(?:not|nobody|none|never|nothing|without|missing|pending|nahi[n]?|nhi|bina|baaki|baki)\b|\bun(?!i|der|til)\w+ed\b|नहीं|नही|बिना|बाकी", re.I)
_LET = wording.LETTER
_BY = re.compile(rf"({_LET}+(?: {_LET}+)?)[\s-]*(?:wise\b|ke hisaa?b se|ke mutabi[qk]|के हिसाब से|के अनुसार|के मुताबिक|वार(?!{_LET}))|(?<!{_LET})(?:by|per|for each|each|every|har|prati|हर|प्रति)\s+({_LET}+(?: {_LET}+)?)", re.I)


def _invented(sheet: Sheet, plan: Plan, request: str, used: Sequence[Frame]) -> list[str]:
    """Classes a condition picks although the user does not speak of them. In Hindi letters it cannot be told."""
    if re.search(r"[\u0900-\u097F]", request):
        return []
    spoken = idkey(f"{request} {plan.wants} " + " ".join(a.means for a in plan.asks))
    words = {checker._stem(w) for w in wording.split(f"{request} " + " ".join(a.means for a in plan.asks))}
    gone = removal.cells(plan)
    return [str(v) for u in used for c, kind in u.kinds.items() if kind == "text" and u.df[c].nunique() <= 40 for v in u.df[c].dropna().unique()
            if len(str(v)) > 3 and str(v) not in gone and not says_no(v) and not when.is_time(str(v)) and re.search(rf"(?<!\w){re.escape(str(v))}(?!\w)", sheet.only, re.I) and idkey(str(v)).rstrip("s") not in spoken
            and not any(checker._stem(w) in group and group & words for w in wording.split(str(v)) for group in checker._ALIKE)]


_OVER = re.compile(r"\b(?:expir\w*|end(?:s|ed|ing)?|matur\w*|(?:over)?due|lapsed?|renew\w*|valid|run(?:s|ning)? out|kh?at[ae]?m|samapt|poor[aie] ho)\b|खत्म|ख़त्म|समाप्त|देय|मियाद", re.I)


def _the_day_is_no_condition(sheet: Sheet, request: str, frames: Sequence[Frame], ends: Any) -> str:
    """"What is prepaid on 31 March, for every policy" names the day the figures are worked out for. It does not ask for the policies that end by
    then, so such a condition of the model is left out. Returns the column it was put on."""
    spoken = re.sub(r"\b(?:year|period|month|quarter)[ -]?(?:end(?:ed|ing)?)\b", " ", _TO_A_DAY.sub(" ", unicodedata.normalize("NFC", request)), flags=re.I)
    if not sheet.only or ends is None or _OVER.search(spoken) or re.search(r"(?<!\bon )\bor\b", sheet.only, re.I):
        return ""
    ahead = [k for f in frames if f.name in sheet.tables for k, kind in f.kinds.items() if kind == "date" and _AHEAD.search(k)]
    for part in re.split(r"\s+and\s+", sheet.only):
        m = re.fullmatch(r"\s*(.+?)\s*(?:is |are )?(?:<=|>=|<|>|on or before|on or after|before|after|up to|till)\s*(?:the )?(period[_ ]end|.*\d.*)", part, re.I)
        column = next((k for k in ahead if m and idkey(k) == idkey(m[1])), "")
        if not m or not column:
            continue
        day = ends if re.match("period", m[2], re.I) else pd.to_datetime(m[2].strip(" '\""), errors="coerce", dayfirst=not re.match(r"\W*\d{4}", m[2]))
        if day is not None and day == day and pd.Timestamp(day) == pd.Timestamp(ends):
            sheet.only = " and ".join(p for p in re.split(r"\s+and\s+", sheet.only) if p is not part and p != part)
            return column
    return ""


def _without_the_invented(plan: Plan, request: str, frames: Sequence[Frame], ends: Any = None) -> None:
    """A condition nobody asked for that the model holds on to is left out, and the reply says so."""
    for sheet in plan.sheets:
        if not when.limits(sheet, frames, plan.days, ends) and (column := _the_day_is_no_condition(sheet, request, frames, ends)):
            plan.remarks.append(f"“{sheet.name}” has every row, whatever its {column}: I took {ends:%d-%m-%Y} as the day the figures are worked out for, not as a limit on the rows.")
        plan.remarks += blanks.keyless_stay(sheet, frames, request, bool(_SOME.search(request)))
        names = _invented(sheet, plan, request, [f for f in frames if f.name in sheet.tables])
        if not names:
            continue
        parts = [sheet.only] if re.search(r"\bor\b|\[", sheet.only) else re.split(r"\s+and\s+", sheet.only)
        sheet.only = " and ".join(p for p in parts if not any(re.search(rf"(?<!\w){re.escape(v)}(?!\w)", p, re.I) for v in names))
        plan.remarks.append(f"“{sheet.name}” is not limited to {' and '.join(dict.fromkeys(names))}, because you did not ask for that. Tell me if you want only those.")


def _rows_chosen(plan: Plan, words: str) -> bool:
    """Whether "list the ones where it does not" is answered: the list holds only rows with one answer of a test that stands in the table."""
    if not (_SOME.search(words) or _WRONG_ONES.search(words)) or re.search(r"\d", words):
        return False
    return any(c.how == "work out" and re.match(rf"\s*{re.escape(c.name)}\s*(?:is (?:yes|no)\b|=|[<>])", s.only, re.I) and re.search(r"\bif\b| (?:-|–|minus|less) ", c.rule) for s in plan.sheets for c in s.columns)


def _the_day_alone(words: str, ends: Any) -> bool:
    """Whether the words only name the day everything is counted to, and it is."""
    day = day_said(words)
    rest = _TO_A_DAY.sub(" ", unicodedata.normalize("NFC", words))
    return bool(day and ends is not None and pd.Timestamp(day) == pd.Timestamp(ends) and not [w for w in wording.split(rest) if w not in _LITTLE])


def second_thoughts(plan: Plan, request: str, frames: Sequence[Frame], ends: Any) -> dict[str, str]:
    """What a look at the tables shows to be wrong with a plan that is well formed: in words the model can act on -> what the user is told
    when the second answer is no better."""
    out: dict[str, str] = {}
    for sheet in plan.sheets:
        used = [f for f in frames if f.name in sheet.tables]
        if not used:
            continue
        f = used[0]
        empty = {c: (len(g), blanks.without(u, c)) for u in used for c in u.kinds if 0 < len(g := blanks.lacking(u, c)) < len(u.df)}
        said = " ".join(f"{a.words} {a.means}" for a in plan.asks if not looks_said(a.words) and not _TO_BE_FILLED.search(f"{a.words} {a.means}"))
        met = rules.rows_met(sheet.only, f, ends, request) if sheet.only and len(used) == 1 else None
        where = ", ".join(f"{c} ({n} rows)" for c, (n, _) in empty.items())
        if empty and not re.search(r"blank|empty|missing|not filled|\bnull\b", " ".join([sheet.only, *(c.rule for c in sheet.columns)]), re.I) and (met == [] or not sheet.only and _NOT_THERE.search(said)):
            out[(f'No row of the table meets "{sheet.only}". ' if met == [] else "") + f"The user asks for what is not there or not done. These columns are empty or say no in some rows: {where}. "
                f'For such rows the condition is one of these: {"; ".join(test for _, test in empty.values())}.'] = f"which rows are wanted: I could not tell which of the columns that are empty or say no in some rows ({where}) decides it"
        invented = _invented(sheet, plan, request, used)
        if invented:
            out[f'The condition "{sheet.only}" picks "{invented[0]}", which the user does not speak of. Leave out what he did not ask for.'] = ""
        if not sheet.only and not sheet.first and len(plan.sheets) == 1 and not any(re.search(r"\bsum of\b|\bcount\b|\btotal\b", c.rule, re.I) for c in sheet.columns) and (some := _SOME.search(request)):
            answer = next((c.name for c in sheet.columns if re.search(r"\bif\b.*\belse\b|\bif\b.*\botherwise\b", c.rule, re.I) and re.search(r"\bno\b", c.rule, re.I)), "")
            out[f'The user wants only some of the rows ("{some.group().strip()}"), but the plan lists all of them. Write the condition for these rows in "only", with the headings of the table or the names of the columns of the plan'
                + (f', for example only = "{answer} is No".' if answer else ".")] = "only some of the rows were asked for, but the table lists all of them"
        for m in _BY.finditer(request):
            words = _bare(m.group(1) or m.group(2))
            dates = [c for u in used for c, kind in u.kinds.items() if kind == "date"]
            if dates and words and any(_A_MONTH.fullmatch(w) for w in words) and not re.search(r"month|mahin|महीन|माह", " ".join([sheet.each_row, *(f"{c.name} {c.source} {c.rule}" for c in sheet.columns)]), re.I):
                out[f'The user wants one row for each month: first column "Month" with how = "work out" and rule "month of {dates[0]}", each_row = "month", then "sum of …" for the month.' + (f' "{sheet.only}" is not asked for.' if sheet.only and not _MONTH.search(request) else "")] = "one row for each month"
                continue
            heading = next((c for w in (" ".join(words), words[-1] if m.group(1) else words[0]) for u in used for c, kind in u.kinds.items() if kind in ("text", "id") and idkey(c).rstrip("s") == idkey(w).rstrip("s")), "")
            home = next((u for u in used if heading in u.kinds), None)
            if home is None or home.df[heading].nunique() in (0, 1, len(home.df)):
                continue
            texts = [c for c in sheet.columns if c.how == "copy" and home.kinds.get(c.source) != "number"]
            if [c.source for c in texts] == [heading] and not rules.adds_up(sheet, home):
                sheet.each_row = f"each {heading}"       # the columns are those of one row for each; only the word was missing
            grouped = rules._keys(sheet, home)
            if not (grouped and any(k.source == heading for k in grouped[0])) and not any(heading in c.rule for c in sheet.columns) and not any(idkey(heading) in idkey(s.each_row) for s in plan.sheets):
                out[f'The user wants one row for each {heading}, not one for each {sheet.each_row.removeprefix("each ") or "entry"}: each_row = "{heading}", first column "{heading}", then "sum of …" for the {heading}. Leave out what belongs to single entries.'] = f"one row for each {heading}"
        for c in sheet.columns:
            if c.how == "leave blank" and not c.rule and re.search(r"\d", c.name) and (_COMPARES.search(c.name) or _MOVED.search(c.name) or re.search(r"[<>]|\bover\b", c.name)) or c.how == "leave blank" and not c.rule and any(
                    re.search(r"\b(?:mark|flag|tick|highlight)", a.means, re.I) and re.search(r"\d", a.means) and set(_bare(c.name)) & set(_bare(a.means)) - _LITTLE for a in plan.asks):
                out[f'The column "{c.name}" is left blank, but the figures of the table answer it. Give it how = "work out" and a rule such as: Yes if <column> > 25 or <column> < -25, otherwise No.'] = f"the column “{c.name}”: it is empty, although your figures answer it"
    if _TWICE.search(request) and len(plan.sheets) == 1 and (told := next((f for f in frames if f.name in plan.sheets[0].tables), None)) is not None:
        same = rules._repeated("same Party and same Amount more than once", told.kinds)
        if same and not rules.REPEATS.search(" ".join([plan.sheets[0].only, *(c.rule for c in plan.sheets[0].columns)])):
            out[f'The user looks for entries that stand there twice: one row per entry, the columns of the table, only = "same {same[0]} and same {same[1]} more than once", no rule for the figures.'] = "the entries that stand there twice"
    clause = max(re.split(r"[:;\n]|\.\s", request), key=lambda x: len(listed(x)), default="")
    classes = {idkey(str(v)) for f in frames for k, kind in f.kinds.items() if kind == "text" and f.df[k].nunique() <= 40 for v in f.df[k].dropna().unique()}
    if len(listed(clause)) >= 4 and sum(idkey(re.sub(r"^(?:only|no|not|just|sirf|without)\s+", "", x.strip(), flags=re.I)) in classes for x in listed(clause)) < 2:      # classes of rows are no columns
        heads = checker.words_of([f"{c.name} {c.source} {c.rule}" for s in plan.sheets for c in s.columns] + [s.name for s in plan.sheets])
        bands = [c for s in plan.sheets for c in s.columns if (split := _BAND.fullmatch(c.rule)) and _BAND_DAYS.search(split.group(2))]
        for a in plan.asks:
            for item in dict.fromkeys(listed(a.means)) if a.words.strip(" .") in clause and not looks_said(a.words) else ():
                if _AS_ON.search(item) or len(bands) > 1 and re.search(r"\d+\s*(?:-|–|to|se)\s*\d+|\bdays?\b|\bbands?\b", item, re.I):
                    continue                             # the day of the paper and the bands that stand there already
                if gone := [w for w in checker._words(item) if not checker._held(w, heads) and w not in ("mark", "flag", "tick", "compar", "change", "add", "give", "make")]:
                    out[f'The user lists the columns himself, and "{item}" is not among those of the plan ("{gone[0]}" stands nowhere). Add a column for it with the rule by which it is worked out from the table, and leave out the columns he does not list.'] = f"the column “{item}”"
    return out


_TO_BE_FILLED = re.compile(r"\b(?:blank|empty|khaa?li|leave|chhod\w*|fill)\b|खाली", re.I)


def _paid_twice(sheet: Sheet, request: str, shown: Sequence[Frame]) -> None:
    """"Paid twice" is the same amount to the same party. The second time a bill often has another number, so a list that goes by the
    number of the bill is not enough, unless the message names that column."""
    from audit_agent.workpapers import asked
    f = next((f for f in shown if f.name in sheet.tables), None)
    if f is None or "paid_twice" not in asked.keys(request):
        return
    by, same = rules._repeated(sheet.only, f.kinds), rules._repeated("same Party and same Amount more than once", f.kinds)
    if by and len(same) == 2 and set(by) != set(same) and not any(idkey(c) in idkey(request) for c in by if c not in same):
        sheet.only = f"same {same[0]} and same {same[1]} more than once"


def make(request: str, evidence: Evidence, *, gateway: Gateway | None = None, engagement_id: str = "", before: str = "", without: Sequence[str] = (),
         log: Callable[[str], None] = lambda _: None, may_ask: bool = False) -> tuple[Plan, list[Frame]]:
    """The plan for a request. ``without``: ready-made checks that cannot work on these files. GatewayError when no model can be asked.
    ``may_ask``: a request that can be meant in two ways comes back as a plan with nothing but the question; otherwise it stays open in the plan."""
    gateway = gateway or Gateway()
    said = when.plain(request)
    log("Reading your request against the files…")
    heard = intent.hear(said, gateway, engagement_id)    # first of all: whether rows are to go decides how days and names are read
    dashes = blanks.dashes(list(evidence.frames.values()), request)
    files, shown = outline(evidence, request)
    ends, assumed = counted_to(evidence, request)
    if may_ask and (open_question := removal.question(said, shown, ends)) is not None:
        return Plan(request, question=open_question.text, asked={"words": open_question.words, "options": list(open_question.options)}), shown
    note = layout_for(request, shown)
    messages = _prompt(request, files + (f"\n{'No period is named; count up to' if assumed else 'The period ends on'} {ends:%d-%m-%Y}." if ends else ""),
                       f"USUAL LAYOUT of a working paper on this subject ({note.title}): {note.text}\n\n" if note else "", before, without)
    form = schema([f"Table {n}" for n in range(1, len(shown) + 1)], without)
    masked = Outline([{"headings": list(f.kinds), "rows": [[_show(r[c]) for c in f.kinds] for _, r in f.df.head(SAMPLE).iterrows()]} for f in shown])

    def ask(turns: list[dict[str, str]]) -> Any:
        return gateway.ask(Call("planning", turns, engagement_id=engagement_id, schema=form, timeout=180, prefer_local=False, outline=masked, instruction=messages[0]["content"], request=request,
                                options={"temperature": 0, "num_predict": 1400, "num_ctx": 8192}))

    settled: list[Plan] = []
    reader = removal.Reader(gateway, ends, engagement_id)

    def answered(plan: Plan, words: str) -> bool:
        """What the rows of the tables and the day of the paper show to be done, without a model."""
        return removal.answered(plan, words) or _met_by_rows(plan, words, shown, ends) or _rows_chosen(plan, words) or _the_day_alone(words, ends) or when.answered(plan, words, shown, ends)

    def finished(plan: Plan) -> Plan:
        """What follows from the plan and the files by themselves; once is enough."""
        if any(plan is x for x in settled):
            return plan
        settled.append(plan)
        _drawn(plan)
        if not any(len(listed(a.means)) >= 4 for a in plan.asks):          # the user has said which columns the paper has
            _put_back(plan, note, shown)
        removal.take(plan, request, shown, ends, reader)
        for sheet in plan.sheets:
            _tables_used(sheet, shown)
            _as_one(sheet, shown)
            removal.into(sheet, plan, shown, ends)       # before anything goes by the rows that are left
            groups.from_all(sheet, plan, shown, ends)
            _not_done(sheet, plan, shown)
            _across(sheet, request, shown)
            _whole_series(sheet, plan, shown)
            _finer(sheet, shown, ends)
            _two_sides(sheet)
            _entry_by_entry(sheet, shown, request)
            _only_late(sheet, request)
            _paid_twice(sheet, request, shown)
            _answering(sheet, request)
            _only_wrong(sheet, request, plan)
            _each_beside(sheet, request, shown)
            _ranked_by(sheet, request, shown, plan)
            _still_to_run(sheet, request, shown, ends)
            _still_owed(sheet, request, shown)
            _year_said(sheet, request, shown, ends)
            blanks.no_is_a_word(sheet, plan, shown)
            when.into(sheet, plan, shown, ends)
            removal.into(sheet, plan, shown, ends)
            groups.from_all(sheet, plan, shown, ends)
            groups.as_figures(sheet, shown, ends)
            recount.own_condition(sheet, plan, shown)
            _in_time_order(sheet, request, shown)
            if sheet.order and (first := _BY_TIME.search(request)):        # the order answers these words
                plan.uncovered = [x for x in plan.uncovered if not set(_bare(x)) <= set(_bare(first.group()))]
            _says_which(sheet, plan, shown)
        if len(plan.sheets) > 1:                         # a sheet that only says which day it is
            plan.sheets = [s for s in plan.sheets if not all(c.how == "work out" and re.fullmatch(r"[\s'\"]*(?:period[_ ]end|\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4})[\s'\"]*", c.rule, re.I) for c in s.columns)] or plan.sheets
        plan.sheets = [s for s in plan.sheets if not any(s is not o and s.tables == o.tables and s.only == o.only and s.first == o.first and idkey(s.each_row) == idkey(o.each_row)
                                                         and {_spelt(c.name) for c in s.columns} < {_spelt(c.name) for c in o.columns} for o in plan.sheets)]      # the same rows with fewer columns
        for sheet in plan.sheets:
            _like_with_like(sheet, shown)
            _runs_with_time(sheet, plan, shown)
            _base_shown(sheet, shown)
            _listed(sheet)
            _own_bands(sheet, request, shown)
            _touching(sheet)
            _both_ways(sheet, plan)
            _spread_bands(sheet, plan, shown)
            _band_total(sheet)
            _waits(sheet)
        if re.search(r"\bwh(?:at|ich)\b.*\bmonth", plan.question, re.I) and any(re.search(r"\bmonth", s.each_row, re.I) for s in plan.sheets):
            plan.question = ""                               # every month has its row
        plan.uncovered = [x for x in plan.uncovered if not answered(plan, x)]
        return plan

    def missed(plan: Plan) -> list[Ask]:
        """Wishes nothing in the plan delivers."""
        if not (plan.sheets or plan.procedures) or "explain" in plan.procedures or "read_documents" in plan.procedures:
            return []
        grid = any(sum(bool(re.search(r"^sum of .+ where .+ = '", c.rule)) for c in s.columns) > 1 for s in plan.sheets)      # the classes stand across the top already
        return [a for a, _ in checker.unanswered(plan, gateway, engagement_id) if not (grid and _ACROSS.search(a.words) or answered(plan, a.words))]
    reply = ask(messages)
    plan, wrong = check(reply.data or {}, request, shown, before)
    plan.model, plan.seconds = reply.model, reply.seconds       # known before the plan is checked: another model has to do that
    doubts: dict[str, str] = {} if wrong else second_thoughts(finished(plan), request, shown, ends)
    wrong = wrong or list(doubts)
    lost = [] if wrong else missed(plan)
    wrong += [f'The user asks for "{a.words}" ({a.means}), but nothing in the plan delivers it. Add the sheet, column, condition, check or look that does.' for a in lost]
    if wrong:
        log("Checking the plan…")
        try:
            second = ask([*messages, {"role": "assistant", "content": reply.text}, {"role": "user", "content": "Correct the plan and give it again in full.\n- " + "\n- ".join(wrong[:6])}])
            better, still = check(second.data or {}, request, shown, before)
            better.model = second.model
            open_ = {} if still else second_thoughts(finished(better), request, shown, ends)
            still = still or list(open_)
            if len(still) <= len(wrong) and (better.sheets or better.procedures or better.question):
                lost = missed(finished(better))
                doubts = open_
                plan, seconds = better, plan.seconds + second.seconds
                plan.seconds = seconds
        except GatewayError:
            pass
    plan.doubts = [x for x in doubts.values() if x]
    for a in [*(a for a, _ in _limits_lost(plan, request)), *lost]:      # still lost after the second answer: it is said, not passed over
        if a.words not in plan.uncovered and not answered(plan, a.words):
            plan.uncovered.append(a.words)
    plan = finished(plan)
    _without_the_invented(plan, request, shown, ends)
    for sheet in plan.sheets:
        removal.into(sheet, plan, shown, ends)
    plan.remarks += dashes
    if heard is None or len(said) > intent.MOST:
        plan.doubts.append("whether your message wants some rows left out could not be read" + (" to its end, because it is very long" if heard is not None else ""))
    return plan, shown


# ------------------------------------------------------------------------------------------- a plan that is changed later
def as_asked(plan: Plan, shown: Sequence[Frame]) -> dict[str, Any]:
    """A plan in the form the model writes it."""
    label = {f.name: f"Table {n}" for n, f in enumerate(shown, 1)}
    return {"wants": plan.wants, "asks": [asdict(a) for a in plan.asks], "procedures": [],
            "sheets": [{"name": s.name, "tables": [label[t] for t in s.tables if t in label], "each_row": s.each_row,
                        "columns": [{"name": c.name, "how": c.how, "rule": c.source if c.how == "copy" else c.rule} for c in s.columns],
                        "only": s.only, "order": s.order, "first": s.first} for s in plan.sheets], "looks": [], "question": ""}


def _spelt(text: str) -> str:
    return re.sub(r"\W+", " ", text.casefold()).strip()


def differences(old: Plan, new: Plan) -> list[tuple[str, str, Any, Any]]:
    """What sets two plans apart: (what, on which sheet, before, now)."""
    out: list[tuple[str, str, Any, Any]] = []
    before = {idkey(s.name): s for s in old.sheets}

    def how(c: Column) -> str:
        return "left blank" + (f", then {c.rule}" if c.rule else "") if c.how == "leave blank" else f"the column “{c.source}” of the file" if c.how == "copy" else c.rule
    for s in new.sheets:
        was = before.pop(idkey(s.name), None)
        if was is None:
            out.append((f"Sheet added: {s.name}", s.name, None, ", ".join(c.name for c in s.columns)))
            continue
        mine = {idkey(c.name): c for c in was.columns}
        for c in s.columns:
            held = mine.pop(idkey(c.name), None)
            if held is None:
                out.append((f"Column added: {c.name}", s.name, None, how(c)))
            elif (held.how, held.source, _spelt(held.rule) if held.rule else "", held.rule if re.search(r"[<>=*/+-]", held.rule) else "") != (c.how, c.source, _spelt(c.rule) if c.rule else "", c.rule if re.search(r"[<>=*/+-]", c.rule) else ""):
                out.append((f"Worked out in another way: {c.name}", s.name, how(held), how(c)))
        out += [(f"Column taken out: {c.name}", s.name, how(c), None) for c in mine.values()]
        for what, a, b in (("Rows wanted", was.only or "all rows", s.only or "all rows"), ("Order of the rows", was.order or "as in the file", s.order or "as in the file"), ("One row for each", was.each_row, s.each_row),
                           ("Number of rows", was.first or "all", s.first or "all")):
            if _spelt(str(a)) != _spelt(str(b)) or what == "Rows wanted" and a != b:
                out.append((what, s.name, a, b))
    out += [(f"Sheet taken out: {s.name}", s.name, ", ".join(c.name for c in s.columns), None) for s in before.values()]
    drawn = [(c.kind, c.sheet) for c in old.charts]
    out += [(f"{c.kind.capitalize()} chart added", c.sheet, None, c.of or "the first figure") for c in new.charts if (c.kind, c.sheet) not in drawn]
    return out


_REVISE = """An Excel workbook was made from the plan below. The user has looked at it and wants something changed. The message may be in English, Hindi or Hinglish and badly spelt; "chhoot gaya", "reh gaya", "bhool gaye" and "छूट गया" mean that something was forgotten and has to be added. Write down only the changes that carry the message out, each as one entry. Do not calculate anything; Python does the work.

changes, do = one of:
- "add column": name; how = "copy" (rule = the one column of the table it is taken from), "work out" (rule = in words how, with the names of the columns), or "leave blank" (rule empty) when no table holds it, such as a confirmation, a reference, a signature or remarks; before = the column it stands in front of, or empty for the end.
- "take out column": column. Only when the user wants the whole column gone; to leave out one name or some entries use "rows".
- "work out differently": column, and its new rule.
- "rows": only = the whole condition for the rows that are wanted, with the names of the columns ("<column> > 500000", "<column> is not <the name the user gives>"), or empty when all are wanted; first = how many rows, or 0 for all. "Top 5" is first = 5, only = empty, and an "order" with the highest first.
- "order": order = the column and the direction.
- "one row for each": each_row = what one row stands for from now on.
- "ageing bands": bands = the last day of each band, in order ("30, 60, 90").
- "add sheet": one more table with its own columns, condition and order. "take out sheet": sheet.
- "chart": chart = pie, bar or line."""


def _changes_form(old: Plan, tables: Sequence[str]) -> dict[str, Any]:
    names = {"type": "string", "enum": [s.name for s in old.sheets]}
    columns = {"type": "string", "enum": list(dict.fromkeys(c.name for s in old.sheets for c in s.columns))}
    how = {"type": "string", "enum": ["copy", "work out", "leave blank"]}
    column = _form(name=_text(60), how=how, rule=_text(200))

    def one(do: str, **more: dict[str, Any]) -> dict[str, Any]:
        return _form(do={"type": "string", "enum": [do]}, sheet=names, **more)
    first = {"type": "integer", "minimum": 0, "maximum": 1000}
    kinds = [one("add column", name=_text(60), how=how, rule=_text(200), before={"type": "string", "enum": [*columns["enum"], ""]}), one("take out column", column=columns), one("work out differently", column=columns, rule=_text(200)),
             one("rows", only=_text(160), first=first), one("order", order=_text(80)), one("one row for each", each_row=_text(80)), one("ageing bands", bands=_text(60)), one("take out sheet"), one("chart", chart={"type": "string", "enum": ["pie", "bar", "line"]}),
             _form(do={"type": "string", "enum": ["add sheet"]}, name=_text(60), tables=_list({"type": "string", "enum": list(tables)}, 2), each_row=_text(80), columns=_list(column, 12), only=_text(160), order=_text(80), first=first)]
    return _form(changes={"type": "array", "items": {"anyOf": kinds}, "minItems": 1, "maxItems": 10})


def _band_columns(sheet: dict[str, Any], said: str) -> None:
    """Other limits for the bands of days a sheet has, in the place of the old ones."""
    ends = [int(x) for x in re.findall(r"\d+", said)]
    if len(ends) == 1:                                   # "bands of 45 days": three of them, and the rest
        ends = [ends[0], ends[0] * 2, ends[0] * 3]
    ends = sorted({e for e in ends if e > 1})
    old = [n for n, c in enumerate(sheet["columns"]) if re.search(r"\bdays\b.*[<>]", c["rule"])]
    if not ends or not old:
        return
    what = re.split(r"\s+(?:where|when|if)\s+", sheet["columns"][old[0]]["rule"], maxsplit=1, flags=re.I)[0]
    bands = [(f"0-{ends[0]} days", f"days <= {ends[0]}"), *((f"{a + 1}-{b} days", f"days > {a} and days <= {b}") for a, b in zip(ends, ends[1:])), (f"Over {ends[-1]} days", f"days > {ends[-1]}")]
    rest = [c for n, c in enumerate(sheet["columns"]) if n not in old]
    sheet["columns"] = [*rest[:old[0]], *({"name": n, "how": "work out", "rule": f"{what} where {r}"} for n, r in bands), *rest[old[0]:]]


_OUT = re.compile(r"\b(?:remov\w*|exclud\w*|delet\w*|drop\w*|leav\w* out|tak\w* out|without|except|not include|skip)\b", re.I)
_BANDS = re.compile(r"\b(?:bands?|buckets?|slabs?|age?ing|intervals?|age brackets?)\b", re.I)


def _surely(wish: Ask, before: dict[str, Any], shown: Sequence[Frame]) -> list[dict[str, Any]]:
    """The changes for a wish that can mean one thing only: names of the file left out or picked, and other limits for bands of days.
    Everything else is for the model."""
    text = f"{wish.means} {wish.words}"
    out: list[dict[str, Any]] = []
    for sheet in before["sheets"]:
        frames = [f for n, f in enumerate(shown, 1) if f"Table {n}" in sheet["tables"]]
        if _BANDS.search(text) and re.search(r"\d", wish.words) and any(re.search(r"\bdays\b.*[<>]", c["rule"]) for c in sheet["columns"]):
            ends = [int(b) for _, b in re.findall(r"(\d+)\s*(?:-|–|to|se)\s*(\d+)", wish.words)] or [int(x) for x in re.findall(r"\d+", wish.words)]      # as the user typed them
            out.append({"do": "ageing bands", "sheet": sheet["name"], "bands": ", ".join(map(str, ends))})
        elif (gone := _OUT.search(wish.means)) or re.search(r"\bonly\b", wish.means, re.I):
            for f in frames[:1]:
                for c, kind in f.kinds.items():
                    if kind not in ("text", "id"):
                        continue
                    held = [str(v).strip() for v in f.df[c].dropna().unique() if len(str(v).strip()) > 2]
                    names = [v for v in held if re.search(rf"(?<!\w){re.escape(v)}(?!\w)", text, re.I)] if len(held) < 3000 else []
                    if names and not any(idkey(x["name"]) == idkey(n) for x in sheet["columns"] for n in names):
                        new = " and ".join(f"{c} is not {n}" for n in names) if gone else f"{c} in ({', '.join(repr(n) for n in names)})"
                        out.append({"do": "rows", "sheet": sheet["name"], "only": f"{sheet['only']} and {new}" if sheet["only"] else new, "first": sheet["first"]})
                        break
    return out


_PLACE = re.compile(r"\b(?:before|after|beside|next to|in front|left of|right of|first|between|pehle|pahle|baad|bagal|ke saath)\b|पहले|बाद|बगल", re.I)


def _applied(raw: dict[str, Any], changes: Sequence[dict[str, Any]], message: str = "") -> dict[str, Any]:
    """The plan with the changes made in it. A new column stands after the figures there are, or at the end when it is left blank,
    unless the user names a place."""
    raw = json.loads(json.dumps(raw))
    for c in changes:
        sheet = next((s for s in raw["sheets"] if s["name"] == c.get("sheet")), None)
        do = c.get("do")
        if do == "add sheet":
            raw["sheets"].append({k: v for k, v in c.items() if k != "do"})
        elif sheet is None:
            continue
        elif do == "add column" and not any(idkey(x["name"]) == idkey(c["name"]) for x in sheet["columns"]):
            at = len(sheet["columns"])
            while c["how"] != "leave blank" and at and sheet["columns"][at - 1]["how"] == "leave blank":
                at -= 1
            if _PLACE.search(message):
                at = next((n for n, x in enumerate(sheet["columns"]) if x["name"] == c["before"]), at)
            sheet["columns"].insert(at, {"name": c["name"], "how": c["how"], "rule": c["rule"]})
        elif do == "take out column":
            sheet["columns"] = [x for x in sheet["columns"] if x["name"] != c["column"]]
        elif do == "work out differently":
            for x in sheet["columns"]:
                if x["name"] == c["column"]:
                    x["how"], x["rule"] = "leave blank" if x["how"] == "leave blank" else "work out", c["rule"]
        elif do == "rows":
            sheet["only"], sheet["first"] = c["only"], c["first"]
        elif do == "order":
            sheet["order"] = c["order"]
        elif do == "one row for each":
            sheet["each_row"] = c["each_row"]
        elif do == "ageing bands":
            _band_columns(sheet, c["bands"])
        elif do == "take out sheet" and len(raw["sheets"]) > 1:
            raw["sheets"].remove(sheet)
    return raw


_COLUMN_SAID = re.compile(r"\bcol(?:umn|oumn|um|mn)?s?\b|\bkhan[ae]\b|कॉलम|खान[ाे]|स्तंभ", re.I)


def _only_in_name(plan: Plan) -> list[str]:
    """Sheets whose name promises a limit that no condition of theirs holds."""
    out = []
    for s in plan.sheets:
        limit = re.search(r"\b(?:above|over|below|under|more than|less than|greater than|exceeding|up to|upto|>|<)\s*(?:rs\.?\s*)?([\d,.]+(?:\s*(?:lakhs?|lacs?|crores?|cr|k|thousand))?)", s.name, re.I)
        if limit and not re.search(r"\d", s.only):
            out.append(f'The sheet "{s.name}" is to hold only the rows {limit.group(0)}, but its condition (only) is {repr(s.only) if s.only else "empty"}. Write the condition with the name of the column.')
    return out


_PASSED = re.compile(r"\b(?:over|above|exceed\w*|more than|greater than|higher than|beyond|cross(?:ed|es|ing)?|surpass\w*|outside) (?:the |their |its |of )*((?:(?:[^\W\d_]|[\u0900-\u0963])+ ?){1,3})|((?:(?:[^\W\d_]|[\u0900-\u0963])+ ){1,3})(?:se|से) (?:upar|ooper|zyada|jyada|zyaada|adhik|bad[ae]|aage|ऊपर|ज़्यादा|ज्यादा|अधिक|बड़\w*|आगे)(?!\w)", re.I)
_SHORT_OF = re.compile(r"\b(?:under|below|less than|lower than|smaller than|within|short of) (?:the |their |its |of )*((?:(?:[^\W\d_]|[\u0900-\u0963])+ ?){1,3})|((?:(?:[^\W\d_]|[\u0900-\u0963])+ ){1,3})(?:se|से) (?:kam|neeche|niche|nichey|chhot\w*|कम|नीचे|छोट\w*)(?!\w)", re.I)


def _right_way(sheet: Sheet, said: Sequence[str]) -> None:
    """"Projects above their budget" are those whose spending is more than the budget. Written down the other way round it lists the wrong ones."""
    m = re.fullmatch(r"\s*([^<>=]+?)\s*(<=|>=|<|>)\s*([^<>=]+?)\s*", sheet.only)
    if not m or re.search(r"\d", m.group(1) + m.group(3)) or any(re.search(r"\b(?:not|nahi|nahin|never)\b|n't\b|नहीं", t, re.I) for t in said):
        return
    left, right = ({w for w in _bare(m.group(n)) if len(w) > 2} for n in (1, 3))
    votes = set()
    for text in said:
        for pattern, low in ((_PASSED, True), (_SHORT_OF, False)):
            for hit in pattern.finditer(text):
                words = _bare(hit.group(1) or hit.group(2))
                words = words[:3] if hit.group(1) else words[-2:]
                mine = {side for side, names in (("left", left - right), ("right", right - left)) if any(get_close_matches(w, names, 1, 0.85) for w in words)}
                if len(mine) == 1:                       # the column that is passed has to be the smaller one
                    votes.add((mine.pop() == "right") == low)
    if len(votes) == 1 and votes.pop() != (">" in m.group(2)):
        sheet.only = f"{m.group(1)} {m.group(2).translate(str.maketrans('<>', '><'))} {m.group(3)}"


# "of these bills", "in bills ka": the rows the workbook shows, not all rows of the file
_THESE = re.compile(r"\b(?:these|those|them|above|same|listed|selected|this (?:list|table|sheet))\b|\b(?:in|un) (?:[^\W\d_]+ ){1,3}?(?:ka|ke|ki|ko|se|me|mein|main|par|pe)\b|\b(?:inh?[ie]|unh?[ie]|in[ktm]\w*|un[ktm]\w*|isi|usi|inhe|unhe)\b|(?:इन|उन|इसी|उसी|यही|वही)(?![^\W\d_])|(?:इन|उन)(?:का|के|की|को|में|से)", re.I)


def _of_these(old: Plan, new: Plan, message: str, frames: Sequence[Frame]) -> None:
    """A sheet added to a list of some entries takes in the same entries when the message speaks of them; else the reply says what it takes in."""
    for sheet in new.sheets:
        base = next((s for s in old.sheets if s.only and s.tables == sheet.tables and not s.first), None)
        if base is None or sheet.only or any(idkey(s.name) == idkey(sheet.name) for s in old.sheets):
            continue
        f = next((f for f in frames if f.name in base.tables), None)
        summed = f is not None and rules.adds_up(base, f) and rules._of_the_groups(base, f)[0]      # "customers above 5 lakh" is no condition on one bill
        if _THESE.search(message) and not _ALL_OF_THEM.search(message) and not re.search(r"\bsaar[aei]\b|सारे|सारी", message, re.I) and not summed:
            sheet.only = base.only if re.search(r"\bor\b", base.only) else " and ".join(x if x.startswith(rules.ENTRIES) else f"{rules.ENTRIES} {x}" for x in re.split(r"\s+and\s+", base.only))
        else:
            new.remarks.append(f"“{sheet.name}” takes in all entries of the file, “{base.name}” only those where {base.only}. If you want the same entries in both, tell me.")


def _made_up(old: Plan, new: Plan, message: str, wishes: Sequence[Ask], shown: Sequence[Frame]) -> list[str]:
    """Names in a new condition that neither the user nor any file gives."""
    said = _spelt(" ".join([message, *(a.means for a in wishes), *(s.only for s in old.sheets), *(c for f in shown for c in f.kinds), *(c.name for s in new.sheets for c in s.columns)]))
    out = []
    for sheet in new.sheets:
        for name in re.findall(r"\b[A-Z][a-z]{2,}\b", sheet.only):
            if _spelt(name) not in said and not any(f.df[c].astype(str).str.contains(re.escape(name), case=False).any() for f in shown for c, kind in f.kinds.items() if kind != "number"):
                out.append(f'The condition "{sheet.only}" speaks of "{name}", which the user did not say. Leave it out.')
    return out


def revise(old: Plan, message: str, wishes: Sequence[Ask], evidence: Evidence, *, gateway: Gateway | None = None, engagement_id: str = "", ends: Any = None,
           log: Callable[[str], None] = lambda _: None) -> tuple[Plan, list[Frame], list[tuple[str, str, Any, Any]]]:
    """The plan of a finished workbook, changed as the ``wishes`` of a message say: (the plan, the tables, what is different). What cannot be done stands in ``uncovered``."""
    gateway = gateway or Gateway()
    files, shown = outline(evidence, f"{old.request} {message}", OUTLINE_CHARS // 2)
    every = {**evidence.frames, **shared(evidence.frames)}
    shown += [every[t] for s in old.sheets for t in s.tables if t in every and not any(f.name == t for f in shown)]
    before = as_asked(old, shown)
    text = f"{files}\n" + (f"The period ends on {ends:%d-%m-%Y}.\n" if ends else "") + "\nPLAN OF THE WORKBOOK\n" + "\n".join(
        f'Sheet "{s["name"]}" from {", ".join(s["tables"])}, one row per {s["each_row"] or "row of the table"}' + (f', only: {s["only"]}' if s["only"] else "") + (f', order: {s["order"]}' if s["order"] else "") + "\n"
        + "\n".join(f'  column "{c["name"]}": {c["how"]}' + (f' = {c["rule"]}' if c["rule"] else "") for c in s["columns"]) for s in before["sheets"])
    sure = {n: found for n, a in enumerate(wishes) if (found := _surely(a, before, shown))}
    open_ = [a for n, a in enumerate(wishes) if n not in sure]
    messages = [{"role": "system", "content": _REVISE}, {"role": "user", "content": f"{text}\n\nMESSAGE: {message.strip() if not sure else ' '.join(a.words for a in open_)}\n\nChanges to write down:\n" + "\n".join(f"- {a.means}" for a in open_)}]
    form = _changes_form(old, [f"Table {n}" for n in range(1, len(shown) + 1)])
    masked = Outline([{"headings": list(f.kinds), "rows": []} for f in shown])
    log("Changing the plan of the workbook…")

    def ask(turns: list[dict[str, str]]) -> Any:
        return gateway.ask(Call("planning", turns, engagement_id=engagement_id, schema=form, timeout=180, prefer_local=False, outline=masked, instruction=_REVISE, request=message,
                                options={"temperature": 0, "num_predict": 900, "num_ctx": 8192}))

    intent.hear(when.plain(message), gateway, engagement_id, later=True)
    said = {checker._stem(w) for w in _bare(" ".join([message, *(a.means for a in wishes)]))}
    reader = removal.Reader(gateway, ends, engagement_id)

    def settled(data: dict[str, Any]) -> tuple[Plan, list[str], list[tuple[str, str, Any, Any]]]:
        changes = [*(c for found in sure.values() for c in found), *(data.get("changes") or [])]
        # a column changes or goes only when the user speaks of it: leaving out a customer is no wish to lose the column of the customers
        more = re.search(r"\b(?:add|include|another|new|also|extra)\b", " ".join(a.means for a in open_), re.I)
        changes = [c for c in changes if c.get("do") not in ("take out column", "work out differently") or {checker._stem(w) for w in _bare(c["column"])} - _LITTLE & said or _COLUMN_SAID.search(message) and not more]
        plan, wrong = check({**_applied(before, changes, message), "asks": [asdict(a) for a in wishes]}, message, shown, old.wants, json.dumps(before["sheets"], ensure_ascii=False))
        plan.looks, plan.dropped = [], []                # read on their own
        _of_these(old, plan, message, shown)
        plan.request, plan.wants, plan.procedures, plan.question, plan.charts = f"{old.request.rstrip('. ')}. {message.strip()}", old.wants, [], "", []
        for n, sheet in enumerate(plan.sheets):
            same = next((s for s in old.sheets if idkey(s.name) == idkey(sheet.name)), None)
            if same is not None and next(s for s in before["sheets"] if s["name"] == same.name) == next((s for s in as_asked(plan, shown)["sheets"] if s["name"] == sheet.name), None):
                plan.sheets[n] = same                    # nothing was changed in it
                continue
            _like_with_like(sheet, shown)
            _runs_with_time(sheet, plan, shown)
            _listed(sheet)
            _own_bands(sheet, f"{old.request} {message}", shown)
            _touching(sheet)
            _both_ways(sheet, plan)
            _spread_bands(sheet, plan, shown)
            _band_total(sheet)
            _waits(sheet)
        plan.days = when.follow(old.days, message, ends)
        plan.removed, undone = removal.follow(old.removed, message)
        removal.take(plan, message, shown, ends, reader, later=True)
        if plan.days != old.days:                        # "only those after 31 March": read by the program, whatever the model made of it
            plan.sheets = [copy.copy(s) for s in plan.sheets]
            for sheet in plan.sheets:
                when.into(sheet, plan, shown, ends)
        for n, sheet in enumerate(plan.sheets):          # what is to go is read by the program too, and stays out of the sheets that are added later
            new_one = copy.copy(sheet)
            removal.put_back(new_one, undone)
            removal.into(new_one, plan, shown, ends)
            groups.from_all(new_one, plan, shown, ends)
            if sheet not in old.sheets:
                groups.as_figures(new_one, shown, ends)
                recount.own_condition(new_one, plan, shown)
            plan.sheets[n] = sheet if new_one == sheet else new_one
        plan.already = [f"“{c['column']}” is already {c['rule']}" for c in changes if c.get("do") == "work out differently" and _applied(before, [c]) == before]
        there = {s.name for s in plan.sheets}
        plan.charts = [c for c in old.charts if c.sheet in there] + [Chart(message.strip(), c["chart"], c["sheet"]) for c in changes if c.get("do") == "chart" and c["sheet"] in there]
        return plan, wrong, differences(old, plan)
    reply = ask(messages) if open_ else Reply("", {}, "", old.model, 0.0, {})
    plan, wrong, changed = settled(reply.data or {})
    plan.model = reply.model
    wrong += _made_up(old, plan, message, wishes, shown)

    def undone(plan: Plan, changed: Sequence[Any]) -> list[Ask]:
        """Each change was written down for a wish; only when there are fewer changes than wishes one of them may be lost."""
        return checker.undone(plan, changed, gateway, engagement_id) if len(changed) + len(plan.already) < len(plan.asks) else []
    lost = undone(plan, changed)
    wrong += [f'The user says "{a.words}" ({a.means}), but none of the changes does it.' for a in lost]
    wrong += _only_in_name(plan)
    if wrong and open_:
        log("Checking the changed plan…")
        try:
            second = ask([*messages, {"role": "assistant", "content": reply.text}, {"role": "user", "content": "Correct the changes and give them again in full.\n- " + "\n- ".join(wrong[:6])}])
            better, _, other = settled(second.data or {})
            better.model = second.model
            if other or not changed:
                plan, changed, lost = better, other, undone(better, other)
        except GatewayError:
            pass
    plan.uncovered = list(dict.fromkeys([*(a.words for a in lost), *(a.words for a, _ in _limits_lost(plan, message))]))
    plan.uncovered = [x for x in plan.uncovered if not when.answered(plan, x, shown, ends) and not removal.answered(plan, x)]
    carried = {c.name for s in plan.sheets for c in s.columns}
    plan.cautions = {**{k: v for k, v in old.cautions.items() if k in carried}, **plan.cautions}
    plan.answers = {**old.answers, **plan.answers}
    plan.asks = [*old.asks, *plan.asks]
    return plan, shown, changed


def to_data(plan: Plan) -> dict[str, Any]:
    """The plan as plain data, to be kept with the conversation. The looks are kept with the other changes of the look."""
    return {**{k: v for k, v in asdict(plan).items() if k not in ("looks", "already", "doubts", "seconds", "question", "dropped", "uncovered")}}


def from_data(data: dict[str, Any]) -> Plan:
    data = dict(data)
    return Plan(**{**data, "asks": [Ask(**a) for a in data["asks"]], "charts": [Chart(**c) for c in data["charts"]],
                   "sheets": [Sheet(**{**s, "columns": [Column(**c) for c in s["columns"]]}) for s in data["sheets"]]})
