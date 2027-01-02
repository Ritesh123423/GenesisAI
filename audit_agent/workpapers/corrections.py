"""What a message asks to change in a workpaper that is already made, read without a model.

"Make the header blue", "figure in row 12 is wrong, should be 4,52,000" and "you missed the TDS check" are three kinds of
correction: the look, a figure, a check. ``read`` puts the message in plain English words first (typos, Hinglish and Hindi
included), takes the numbers, rows, cells and quoted words out of it, splits it into its separate wishes, and says of each
which kind it is. What it cannot tell it returns as one short question; a message that is not about the workpaper at all
gives nothing, and the rest of the assistant takes it. revision.py carries the wishes out.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields, replace
from typing import Any, Iterable, Sequence

# ------------------------------------------------------------------------------------------ what can be asked for


@dataclass
class Look:
    """One change of the look: ``do`` this to ``part`` of ``sheets`` (every sheet when empty)."""
    part: str                 # header, title, totals, flagged, figures, text, row, cell, column, tab, sheet
    do: str                   # fill, colour, bold, italic, underline, size, font, width, wrap, align, number, borders, gridlines, freeze, filter, page, hide, rename, add column
    value: Any = None
    sheets: list[str] = field(default_factory=list)
    at: str = ""              # which row, cell or column
    words: str = ""           # the user's own words


@dataclass
class Figure:
    """A figure that is wrong: every clue the message gives to where it stands, and what it should be."""
    words: str
    new: float | None = None
    old: float | None = None
    row: int | None = None
    cell: str = ""
    column: str = ""          # a column letter
    sheets: list[str] = field(default_factory=list)
    clues: list[str] = field(default_factory=list)      # other telling words: a party, an employee, a column heading
    scale: float = 0.0        # 1e5 when it was typed as "4.52 lakh"; -1 when it is known to be in the unit of the statement
    signed: bool = False      # typed with a minus sign or in brackets
    percent: bool = False     # typed as "15%": it is a rate, whether the cell holds 15 or 0.15
    file: str = ""            # a client file: then ``row`` and ``cell`` are places in it
    unsure: bool = False      # only a name and a number were given: to be asked before it is changed
    home: dict[str, Any] = field(default_factory=dict)      # the very cell of the client's file, once it is known
    heading: str = ""         # the heading it stands under, when that is known for certain
    text: str = ""            # words, not a figure, to be put into the cell
    why: str = ""             # the reason the user gives for the change (see grounds.py)
    proof: str = ""           # the evidence the user names for it
    proof_file: str = ""      # the file of the engagement that evidence is, when the program holds it


@dataclass
class Check:
    """A check that was left out. ``keys`` of full_review.CATALOGUE it means; none when the program has no such check."""
    words: str
    name: str
    keys: list[str] = field(default_factory=list)
    soft: bool = False        # "also check payroll": a correction only when the workbook does not have it yet


@dataclass
class Wording:
    """A name or a text that is wrong. ``what``: client, period, prepared, reviewed, or text."""
    words: str
    what: str
    new: str
    old: str = ""


@dataclass
class Change:
    """Another make-up of the tables: a column, a condition, an order, one more sheet. ``means``: the change in plain English."""
    words: str
    means: str
    part: str = ""            # the words of the message that ask for just this
    asked: dict[str, Any] = field(default_factory=dict)      # the question put about it: the message, the words it is about, and the answer; or the balance sheet date it asked for


@dataclass
class Undo:
    words: str


@dataclass
class Unclear:
    """It is about the workpaper, but what is wanted cannot be told."""
    words: str
    question: str
    options: list[str] = field(default_factory=list)
    lacks: str = ""           # what an answer would give: "new", "target", "check", "name", "grounds", or nothing in particular
    held: Any = None          # what is already known, for the answer to complete
    choices: list[Any] = field(default_factory=list)        # for each option what it adds to ``held``; None drops the wish


@dataclass
class Setting:
    """A limit or a sample size a check works with ("use 20% instead")."""
    words: str
    what: str = "limits"      # or "sample"
    said: str = ""            # the setting in words the checks read, when the user's own words may not be enough


@dataclass
class Known:
    """What the reader has to know of the workbook: the names of its sheets, and the words that stand in it."""
    sheets: list[str] = field(default_factory=list)
    words: set[str] = field(default_factory=set)
    files: list[str] = field(default_factory=list)
    numbered: set[tuple[str, str]] = field(default_factory=set)       # ("as", "7"): a number that is part of a name in the workbook
    figures: set[float] = field(default_factory=set)                  # the amounts that stand in it
    days: set[Any] = field(default_factory=set)                       # the dates its headings name
    others: list[str] = field(default_factory=list)                   # those of the files it was not made from


JOINS = r"because|since|kyunki|as"       # a reason or a source follows


def numbered_names(texts: Iterable[Any]) -> set[tuple[str, str]]:
    """Numbers that belong to the name before them in the headings of a workbook: "Ind AS 7 class", "Note 12", "Section 194C"."""
    return {(m.group(1).casefold(), m.group(2)) for t in texts if isinstance(t, str) and len(t) <= 80 and not t.startswith("=") for m in _NUMBERED.finditer(t)}


_NUMBERED = re.compile(r"([^\W\d_]{2,})\s+(\d{1,4})(?![\d,.]*\d|\s*%)")


def without_numbered_names(message: str, known: Known) -> str:
    """The message without the numbers that only belong to a name of the workbook, so that none is taken for a figure or a row."""
    return _NUMBERED.sub(lambda m: m.group(1) if (m.group(1).casefold(), m.group(2)) in known.numbered and m.group(1).casefold() not in _PLACES else m.group(), message)


_PLACES = {"row", "rows", "line", "lines", "column", "cell", "sheet", "no", "sr", "number", "to", "by", "of", "is", "be", "size", "font"}


# ------------------------------------------------------------------------------------------ plain words

COLOURS = {
    "red": "C00000", "green": "548235", "blue": "2F75B5", "yellow": "FFD966", "orange": "ED7D31", "purple": "7030A0", "violet": "7030A0", "pink": "F4B6C2", "grey": "808080", "gray": "808080",
    "black": "000000", "white": "FFFFFF", "brown": "7B4B2A", "teal": "008080", "cyan": "00B0F0", "aqua": "00B0F0", "turquoise": "40E0D0", "navy": "1F3864", "maroon": "800000", "gold": "BF9000",
    "beige": "F5F5DC", "cream": "FFFDD0", "olive": "808000", "magenta": "C2185B", "lavender": "D9D2E9", "peach": "FCE4D6", "silver": "BFBFBF", "indigo": "3F51B5", "lime": "92D050",
}
LIGHT = {"red": "F8CBAD", "green": "C6E0B4", "blue": "BDD7EE", "yellow": "FFF2CC", "orange": "F8CBAD", "purple": "D9D2E9", "violet": "D9D2E9", "pink": "FADADD", "grey": "D9D9D9", "gray": "D9D9D9", "brown": "E0C9A6", "gold": "FFE699"}
DARK = {"red": "8B0000", "green": "375623", "blue": "1F3864", "yellow": "BF9000", "orange": "C55A11", "purple": "4B0082", "violet": "4B0082", "pink": "C2185B", "grey": "404040", "gray": "404040", "brown": "4E2A14", "gold": "806000"}
FONTS = {f.casefold(): f for f in ("Arial", "Calibri", "Cambria", "Times New Roman", "Verdana", "Tahoma", "Georgia", "Garamond", "Helvetica", "Aptos", "Century Gothic", "Courier New", "Segoe UI", "Book Antiqua",
                                   "Trebuchet MS", "Consolas", "Mangal", "Kokila", "Nirmala UI", "Bookman Old Style", "Palatino Linotype")} | {"times": "Times New Roman", "times roman": "Times New Roman", "courier": "Courier New", "trebuchet": "Trebuchet MS"}

_CHAHIYE = r"cha+h?i?y?e+n?"
_GAYA = r"(?:ga?y[aei]+|g[aei]+)(?:\s+h(?:ai|e|ain))?"
_NAHI = r"(?:na+h?i+n?|nhi+|nai)"
_DO = r"(?:\s*(?:do|dijiye|dena|dein|de|dijie|dijiyega))?"
_ROMAN = [(re.compile(pattern, re.I), plain) for pattern, plain in (
    (rf"\b(?:sahi|theek|thik|correct|right)\s+{_NAHI}\b(?:\s+h(?:ai|e|ain))?", " wrong "), (r"\b(?:sahi|thee?k|thik)\s+h(?:ai|e|ain)\b", " okay "),
    (rf"\b(?:ho+n[aie]|aan[aie]|aayega|rehna|kar\s*n[aie]|karn[aie]|likhna|rakhna)\s+{_CHAHIYE}\b(?:\s+th[aei])?", " should be "),
    (r"\b(?:ho+g[aie]|ho+\s+ga)\b(?:\s+(?:na|ji))?", " should be "),
    (r"\bki\s+jag[ae]h?\s*(?:par|pe)?\b|\bke\s+b[ai]dle\b|\bke\s+baja+ye?\b", " insteadof "),
    (rf"\b(?:chh?[ou]+t|reh|rah|chh?[ou]+d|bh?[ou]+l|miss)\s+(?:(?:ho|kar)\s+)?(?:{_GAYA}|di?y[aei](?:\s+h(?:ai|e))?)", " missed "),
    (rf"\b{_NAHI}\s+(?:ki?y[aei]|kar[aei]|hu[aie]|di?y[aei]|dikh\w*|mil\w*|dal[aei]|da+l[aei]|jod[aei])\b(?:\s+h(?:ai|e|ain))?", " not done "),
    (rf"\b{_NAHI}\b(?:\s+h(?:ai|e|ain))?|\bmat\b", " not "),
    (rf"\bbadal{_DO}\b|\bbadl[oae]\w*\b", " change "), (rf"\bhat[ae]+{_DO}\b|\bhatao\b|\bmita{_DO}\b|\bnika+l{_DO}\b|\bhatwao\b", " remove "),
    (rf"\bjod+{_DO}\b|\bjodo\b|\bda+l{_DO}\b|\bda+lo\b|\blaga+{_DO}\b|\blagao\b", " add "), (rf"\bdikha+{_DO}\b|\bdikhao\b", " show "), (rf"\bchh?u?pa+{_DO}\b|\bchh?upao\b", " hide "),
    (rf"\bkar{_DO}\b|\bkr{_DO}\b|\bkardo\b|\bkrdo\b|\bkaro\b|\bkro\b|\bkijiye(?:ga)?\b|\bkar(?:na|ein|en|ke|wao)\b|\bbana+{_DO}\b|\bbanao\b|\bbnao?\b|\bbnado\b|\brakho\b|\brakh{_DO}\b", " make "),
    (r"\bpehle\s+(?:jais\w*|wal\w*)\b|\bwapa+s\b", " undo "), (r"\bis\s+sa+l\b", " current year "), (r"\b(?:pichh?l[aei]|last)\s+sa+l\b", " previous year "),
)]
_ROMAN_WORDS = {w: plain for plain, group in {
    "wrong": "galat ghalat glt galt", "correct": "sahi theek thik", "bigger": "bada badi bade bdaa bara", "smaller": "chhota chota chhoti choti chhote chote", "bold": "mota moti mote", "wider": "chauda chaudi chaude chaura choda",
    "narrower": "patla patli patle", "blue": "neela neeli neele nila nili nile", "red": "laal lal", "green": "hara hari hare", "yellow": "peela peeli peele pila pili", "black": "kaala kaali kaale kala kali", "white": "safed safaid",
    "orange": "narangi", "pink": "gulabi", "purple": "baingani jamuni", "brown": "bhura bhoora", "light": "halka halki halke", "dark": "gehra gahra gadha gaadha", "grey": "slaiti sleti", "sky blue": "aasmani asmani", "gold": "sunehra",
    "also": "bhi", "and": "aur evam", "in": "me mein mai mei main", "this": "ye yeh is iss isme ismein iska iski isko", "top": "upar", "bottom": "neeche niche", "row": "pankti laain", "column": "khana stambh", "amount": "rakam rakm raqam rashi",
    "header": "shirshak", "name": "naam", "year": "saal", "previous": "pichla pichle pichli", "what": "kya", "who": "kaun kon", "which": "kaunsa kaunsi kaunse konsa konsi konse", "much": "kitna kitni kitne", "why": "kyu kyun kyon", "where": "kahan kaha kidhar", "want": "chahiye chaiye chahie chahye", "check": "jaanch janch jach", "again": "dobara",
    "": "ka ki ke ko se hai hain he tha thi the ho wala wali wale mujhe mere mera meri hume hamare zara jara thoda thodi bhai sir ji na toh to phir fir ab abhi kripya par pe",
}.items() for w in group.split()}
_SURELY_ROMAN = frozenset("""galat ghalat glt sahi theek thik chahiye chaiye chahie chahye karo kardo krdo kar kr kro karna hai hain nahi nahin nhi neela neeli laal hara peela kaala safed bhi aur mein gaya gayi gaye gya reh bhool bhul chhoot chhut chut hatao hata badlo
badal jodo jod dalo dal daal wala wali wale isme ismein yeh ye pichle upar neeche bada chhota mota kijiye banao bana dikhao rakam jagah wapas thoda mujhe ka ki ke ko""".split())
_HINDI_PHRASES = [(re.compile(pattern), plain) for pattern, plain in (
    ("(?:सही|ठीक)\\s+नहीं(?:\\s+(?:है|हैं))?", " wrong "), ("(?:होना|होनी|होने|आना|करना)\\s+चाहिए(?:\\s+(?:था|थी|थे))?", " should be "), ("की\\s+जगह|के\\s+बदले|के\\s+बजाय", " insteadof "),
    ("(?:छूट|रह|भूल|छोड़)\\s+(?:गया|गई|गए|गयी|गये|दिया|दी)(?:\\s+(?:है|हैं))?", " missed "), ("नहीं\\s+(?:किया|की|किए|हुआ|हुई|दिया|दी|दिखा|मिला)(?:\\s+(?:है|हैं))?", " not done "), ("नहीं(?:\\s+है)?", " not "),
    ("बदल\\s*(?:दो|दीजिए|दें)|बदलो|बदलें", " change "), ("हटा\\s*(?:दो|दीजिए|दें)|हटाओ|हटाएं", " remove "), ("जोड़\\s*(?:दो|दीजिए|दें)|जोड़ो|जोड़ें|डाल\\s*(?:दो|दीजिए)|डालो|लगाओ|लगा\\s*दो", " add "),
    ("कर\\s*(?:दो|दीजिए|दें)|करो|करें|कीजिए|बना\\s*(?:दो|दीजिए|दें)|बनाओ|बनाएं", " make "), ("पहले\\s+जैसा|वापस", " undo "), ("इस\\s+साल", " current year "), ("पिछले\\s+साल", " previous year "),
)]
_HINDI_WORDS = {w: plain for plain, group in {
    "wrong": "गलत ग़लत", "correct": "सही ठीक", "header": "हेडर शीर्षक हेडिंग", "title": "टाइटल", "blue": "नीला नीली नीले", "red": "लाल", "green": "हरा हरी हरे", "yellow": "पीला पीली पीले", "black": "काला काली काले", "white": "सफेद सफ़ेद", "orange": "नारंगी", "purple": "बैंगनी जामुनी", "brown": "भूरा भूरी भूरे", "sky blue": "आसमानी", "gold": "सुनहरा सुनहरी सुनहरे",
    "pink": "गुलाबी", "grey": "ग्रे स्लेटी", "bold": "बोल्ड मोटा मोटी मोटे", "bigger": "बड़ा बड़ी बड़े", "smaller": "छोटा छोटी छोटे", "wider": "चौड़ा चौड़ी चौड़े", "row": "पंक्ति लाइन रो कतार", "column": "कॉलम स्तंभ", "sheet": "शीट", "cell": "सेल", "figure": "आंकड़ा फिगर संख्या",
    "amount": "राशि रकम अमाउंट", "check": "जांच जाँच चेक", "tds": "टीडीएस", "gst": "जीएसटी", "payroll": "वेतन पेरोल सैलरी तनख्वाह तनख़्वाह पगार", "depreciation": "मूल्यह्रास डेप्रिसिएशन", "bank": "बैंक", "total": "कुल टोटल योग", "font": "फॉन्ट फ़ॉन्ट", "text": "टेक्स्ट", "colour": "रंग कलर",
    "in": "में", "also": "भी", "and": "और तथा", "name": "नाम", "client": "क्लाइंट ग्राहक", "year": "साल वर्ष", "previous": "पिछले पिछला", "current": "चालू", "this": "यह ये इस इसमें", "light": "हल्का हल्के", "dark": "गहरा गहरे", "want": "चाहिए", "workpaper": "वर्कपेपर कार्यपत्र",
    "": "का की के को से है हैं था थी थे कृपया जी पर तो दो मुझे वाला वाली वाले",
}.items() for w in group.split()}
_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")

# Words this module looks for; a misspelt one is put right before it is read.
_VOCABULARY = frozenset("""header headers heading headings title titles total totals column columns colour colours color colors sheet sheets font fonts text bold italic italics underline underlined size width wider narrower wrap align alignment centre center borders border gridlines gridline
decimals decimal commas comma format formatting freeze filter landscape portrait hide unhide rename remove delete highlight highlighted highlighting background figure figures amount amounts number numbers value values should wrong incorrect correct change replace instead update missed missing forgot forgotten
skipped omitted include included check checks procedure procedures test workpaper workpapers workbook payroll depreciation ledger ratios analytical reconciliation sample sampling invoice invoices payments suppliers leases agreement balance statement previous current
bigger smaller larger increase decrease reduce undo revert yellow orange purple black white brown green maroon light client company period prepared reviewed salary receivables payables turquoise lavender violet blue grey""".split())
_SHORT = {"hdr": "header", "hdrs": "headers", "col": "column", "cols": "columns", "clr": "colour", "fig": "figure", "figs": "figures", "amt": "amount", "amts": "amounts", "shd": "should", "shld": "should", "wrng": "wrong", "chk": "check", "chng": "change", "chnge": "change", "pls": "please", "plz": "please",
          "u": "you", "wp": "workpaper", "wps": "workpapers", "bg": "background", "bkg": "background", "color": "colour", "colors": "colours", "gray": "grey", "didnt": "did not", "didn't": "did not", "didn’t": "did not", "havent": "have not", "haven't": "have not", "hasnt": "has not", "hasn't": "has not",
          "wasnt": "was not", "wasn't": "was not", "isnt": "is not", "isn't": "is not", "doesnt": "does not", "doesn't": "does not", "dont": "do not", "don't": "do not", "shoud": "should", "shud": "should", "shuld": "should", "py": "previous year", "cy": "current year", "tb": "trial balance", "brs": "bank reconciliation",
          "far": "fixed asset register", "dep": "depreciation", "dept": "depreciation", "depn": "depreciation", "reco": "reconciliation", "missd": "missed", "mised": "missed", "forgt": "forgot", "blu": "blue", "whte": "white", "ylw": "yellow", "ur": "your", "wrkpaper": "workpaper", "no.": "no"}


# Words of their own that are one letter away from one above
_OTHER_WORDS = frozenset("""agreements assignment blank block chance charge correctly currency currently delegate filler formal former formats front fronts greet guideline hearing heater heating large larges leased leaves payment periodic precious preparer prepares
previously ration rations reduced remote removed renamed replaced reviewer sheep sheer shipped shoulder simple sizes skipper slipped smallest stamping stapling sweet tiles title titled underlying updates value valued valuer while white wider wiper write""".split())


def _everyday() -> frozenset[str]:
    from audit_agent.agent import request_reader
    from . import asked
    return frozenset(asked._PLAIN | asked._SOURCES | request_reader.PLAIN | set(request_reader.VOCABULARY))


def _spelt(token: str, known: set[str]) -> str:
    from audit_agent.agent.request_reader import _distance
    if token in _SHORT:
        return _SHORT[token]
    if len(token) < 4 or not token.isalpha() or token in _VOCABULARY or token in known or token in _everyday():
        return token
    if token in _OTHER_WORDS:
        return token
    if len(token) == 4:   # "bleu", "bodl": two letters changed places, nothing else
        return next((w for w in sorted(_VOCABULARY) if len(w) == 4 and sorted(w) == sorted(token) and _distance(token, w, 1) == 1), token)
    limit = 1 if len(token) <= 7 else 2
    near = sorted((_distance(token, w, limit), w) for w in _VOCABULARY if abs(len(w) - len(token)) <= limit
                  and (w[0] == token[0] or w[:2] == token[1::-1]))   # the first letter is seldom the wrong one: "borrower" is not "narrower"
    if not near or near[0][0] > limit:
        return token
    best = [w for d, w in near if d == near[0][0]]
    return best[0] if len(best) == 1 or len({w.rstrip("s") for w in best}) == 1 else token


def plain(text: str, known: set[str] = frozenset()) -> str:   # type: ignore[assignment]
    """The message in plain English words, lower case. Marks this module put into it (#0, @row0) pass through."""
    text = " ".join(text.translate(_DIGITS).casefold().split())
    if re.search("[\u0900-\u097f]", text):
        for pattern, word in _HINDI_PHRASES:
            text = pattern.sub(word, text)
        text = re.sub("[\u0900-\u097f]+", lambda m: f" {_HINDI_WORDS.get(m.group(), _router_word(m.group()))} ", text)
    if set(re.findall(r"[a-z]+", text)) & _SURELY_ROMAN:
        for pattern, word in _ROMAN:
            text = pattern.sub(word, text)
        text = re.sub(r"(?<![@#\w])[a-z]+(?![\w'])", lambda m: _ROMAN_WORDS.get(m.group(), m.group()) if m.group() not in ("the", "to") else m.group(), text)
    text = re.sub(r"(?<![@#\w])[a-z][a-z'’]*\.?(?!\w)", lambda m: _spelt(m.group(), known) if not m.group().endswith(".") or m.group() in _SHORT else _spelt(m.group()[:-1], known) + ".", text)
    text = re.sub(r"\b(?:last|prior|earlier)\s+year\b(?!'?s?\s+(?:format|work))", "previous year", text)
    return " ".join(text.split())


def in_english(word: str) -> str:
    """A Hindi word as the plain English word it stands for; any other word as it is."""
    return _HINDI_WORDS.get(word) or _router_word(word)


def _router_word(token: str) -> str:
    from audit_agent.agent import task_router
    return task_router._HINDI_WORDS.get(task_router._hindi_key(token)) or token


# ------------------------------------------------------------------------------------------ numbers and places taken out of the message

@dataclass
class Amount:
    value: float
    scale: float = 0.0
    signed: bool = False
    percent: bool = False
    year: bool = False        # typed as a bare 2026: more likely a year than a figure


@dataclass
class Taken:
    """The numbers, rows, cells and quoted words of a message; the text has a mark (#0, @row0, @cell0, @col0, @q0) where each stood."""
    text: str = ""
    amounts: list[Amount] = field(default_factory=list)
    rows: list[int] = field(default_factory=list)
    cells: list[str] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    quotes: list[str] = field(default_factory=list)
    roman: bool = False       # Hindi or Hinglish, where "4,25,000 nahi 4,52,000" names the wrong figure first


_SCALES = {"lakh": 1e5, "lac": 1e5, "l": 1e5, "crore": 1e7, "cr": 1e7, "thousand": 1e3, "hazar": 1e3, "hazaar": 1e3, "k": 1e3}
_AMOUNT = re.compile(r"(?<![\w.@#/-])(?P<mark>(?:rs|inr|npr|rupees?)\.?\s*|₹\s*)?(?P<number>\(\s?-?\d[\d,]*(?:\.\d+)?\s?\)|[-−]?\s?\d[\d,]*(?:\.\d+)?)\s*(?:/[-=])?\s*(?P<scale>lakhs?|lacs?|crores?|cr|thousands?|hazaa?r|k|l)?(?![\w%]|\s*(?:%|per\s*cent\b))", re.I)
_PERCENT = re.compile(r"(?<![\w.@#/-])(?P<number>-?\d{1,3}(?:\.\d+)?)\s*(?:%|per\s*cent\b)", re.I)
_REFERENCE = re.compile(r"\bgstr?\s*-?\s*\d\s*[ab]?\b|\bsec(?:tion|\.)?\s*\d+\s*[a-z]*(?:\s*\(\w+\))*|\b\d+\s*[a-z]\s*\(\d+\)|\b\d{1,4}[/.-]\d{1,2}[/.-]\d{2,4}\b|\b(?:fy|ay|f\.y\.|year(?:\s+ended)?)\s*(?:\d{2}|(?:19|20)\d\d)(?:\s?[-–/]\s?\d{2,4})?\b(?![.,]?\d)|\b(?:19|20)\d\d\s?[-–/]\s?\d{2,4}\b|"
                        r"\b\d{1,2}(?:st|nd|rd|th)?\s+(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:\s+\d{2,4})?\b|\b(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\s+(?:\d{1,2},?\s+)?(?:19|20)\d\d\b", re.I)
_ROW = re.compile(r"\b(?:rows?|lines?)\s*(?:no\.?|num(?:ber)?s?|nos\.?|#|:)?\s*(?P<a>\d{1,6})(?![\d,.]*\d)(?P<more>(?:\s*(?:,|and|&|or)\s*(?:rows?\s*)?\d{1,6}(?![\d,.]*\d))*)(?!\s*(?:lakh|crore|%))|\b(?P<b>\d{1,6})\s*(?:st|nd|rd|th|vi|va|number|no\.?)?\s+(?:rows?|line)\b", re.I)
_CELL = re.compile(r"\bcell\s+(?P<a>[A-Za-z]{1,2}\s?\d{1,6})\b|(?<![\w/-])(?P<b>[A-Z]{1,2}\d{1,6})(?![\w/-])")
_COLUMN = re.compile(r"\bcol(?:umn|\.)?\s+(?P<a>[A-Z]{1,2}|[b-hj-z])\b(?!')|\b(?P<b>[A-Z])\s+col(?:umn)?\b")
_QUOTED = re.compile(r"“([^”]{1,300})”|\"([^\"]{1,300})\"|‘([^’]{2,300})’|(?<!\w)'([^']{2,300})'(?!\w)")


_NIL = re.compile(r"(?P<before>\b(?:be|to|read|show|say|it|is|as|=))\s+(?:a\s+)?(?:nil|zero)\b(?!\s+(?:decimals?|places?|paise|digits?|rows?|lines?|balances?|values?|figures?|amounts?|rated?))")   # "ESI should be nil"


def take(message: str, known: set[str] = frozenset()) -> Taken:   # type: ignore[assignment]
    """The places and numbers of a message set aside, and the rest in plain words."""
    out = Taken(roman=bool(re.search("[\u0900-\u097f]", message) or set(re.findall(r"[a-z]+", message.casefold())) & _SURELY_ROMAN))
    text = message.translate(_DIGITS)

    def quote(m: re.Match) -> str:
        out.quotes.append(next(g for g in m.groups() if g))
        return f" @q{len(out.quotes) - 1} "

    def cell(m: re.Match) -> str:
        out.cells.append((m.group("a") or m.group("b")).replace(" ", "").upper())
        return f" @cell{len(out.cells) - 1} "

    def column(m: re.Match) -> str:
        out.columns.append((m.group("a") or m.group("b")).upper())
        return f" column @col{len(out.columns) - 1} "

    def row(m: re.Match) -> str:
        marks = []
        for n in [m.group("a") or m.group("b"), *re.findall(r"\d+", m.group("more") or "")]:
            out.rows.append(int(n))
            marks.append(f"@row{len(out.rows) - 1}")
        return f" {' '.join(marks)} "

    def amount(m: re.Match) -> str:
        raw = m.group("number")
        value = float(re.sub(r"[^\d.]", "", raw))
        unit = re.sub(r"s$", "", (m.group("scale") or "").casefold())
        scale = 0.0 if unit == "cr" and "," in raw else _SCALES.get(unit, 0.0)   # "4,52,000 cr" is a credit
        negative = bool(re.search(r"[-−(]", raw))
        out.amounts.append(Amount(round((-value if negative else value) * (scale or 1.0), 4), scale, negative, year=bool(re.fullmatch(r"(?:19|20)\d\d", raw)) and not unit))
        return f" #{len(out.amounts) - 1} "
    text = _QUOTED.sub(quote, text)
    text = _CELL.sub(cell, text)
    text = _COLUMN.sub(column, text)
    text = plain(text, known)
    text = _ROW.sub(row, text)
    references: list[str] = []

    def reference(m: re.Match) -> str:
        references.append(m.group())
        return f" @ref{len(references) - 1}@ "
    text = _REFERENCE.sub(reference, text)

    def percent(m: re.Match) -> str:
        out.amounts.append(Amount(float(m.group("number")), signed=m.group("number").startswith("-"), percent=True))
        return f" #{len(out.amounts) - 1} "
    if re.search(rf"(?:{_SHOULD.pattern}|{_INSTEAD.pattern}|\binsteadof\b|{_WRONG.pattern})|@(?:row|cell)\d", text):   # "the rate in row 9 should be 15%"; else a percentage is a condition, not a figure
        text = _PERCENT.sub(percent, text)
    text = _AMOUNT.sub(amount, text)

    def nothing(m: re.Match) -> str:
        out.amounts.append(Amount(0.0))
        return f"{m.group('before')} #{len(out.amounts) - 1} "
    text = _NIL.sub(nothing, text)
    text = re.sub(r"@ref(\d+)@", lambda m: references[int(m.group(1))], text)
    out.text = " ".join(text.split())
    return out


# ------------------------------------------------------------------------------------------ the signals of each kind

_WRONG = re.compile(r"\b(?:wrong(?:ly)?|incorrectly|incorrect|not\s+(?:correct|right|matching|matched|ok|okay|proper)|error|mistake|mistyped|misread|typo|does\s+not\s+(?:match|agree|tally))\b")
_SHOULD = re.compile(r"\b(?:should|must|shall|has\s+to|have\s+to|needs?\s+to|ought\s+to|supposed\s+to|will)\s+(?:actually\s+|really\s+|instead\s+)?(?:be|read|show|say|have\s+been|have|come|equal)\b|\bshould\b(?=\s+#)|\bcorrect\s+(?:\w+\s+){0,3}?(?:is|as|of|:|=)|\bactual(?:ly)?\s+(?:\w+\s+){0,2}(?:is|was|:|=|#)|\bright\s+(?:figure|amount|value|number)\s+(?:is|:|=)|\bto\s+be\b(?=\s+#)|\bcorrect\b(?=\s*#)")
_CHANGE = re.compile(r"\b(?:change|replace|correct|update|revise|amend|edit|modify|fix|rectify|set|make|put|enter|write|convert|turn)\b")
_INSTEAD = re.compile(r"\binstead\s*of\b|\bin\s+place\s+of\b|\brather\s+than\b")
_PLACE = re.compile(r"@(?:row|cell)\d")
_FIGURE_WORD = re.compile(r"\b(?:figure|amount|number|value|balance|total)s?\b")
_STARTS_WORK = re.compile(r"^(?:(?:please|now|can\s+you|could\s+you|also|and)\s+)*(?:check|verify|find|list|calculate|compute|recalculate|recompute|compare|reconcile|prepare|create|draft|summari[sz]e|explain|show|tell|give|what|why|how|which|who|when|is|are|does|do|did|was|were)\b")

_MISSED = re.compile(r"\b(?:missed|miss|forgot|forgotten|left\s+(?:out|off)|leave\s+out|skipped|omitted|overlooked|ignored)\b|\b(?:is|are|was|were|still|seems?|looks?|find|found|has\s+been|be)\s+(?:also\s+|still\s+)?missing\b|\bmissing\W*$|^(?:the\s+)?missing\b|"
                     r"\bnot\s+(?:been\s+)?(?:done|covered|included|there|performed|carried\s+out|checked|made|added|given|tested|present|available|in\s+(?:it|this|(?:the\s+|your\s+)?(?:work\s*-?\s*papers?|workbook|pack|excel|review|list)))\b|"
                     r"\b(?:did|(?<=you\s)do|(?<=they\s)do|does|have|has)\s+not\s+(?:do|done|check|checked|include|included|cover|covered|perform|performed|add|added|make|made|test|tested|give|given|prepare|prepared|run|see|contain|have|put|look(?:ed)?(?:\s+(?:at|into))?|consider(?:ed)?|verify|verified|review(?:ed)?|examined?|mention(?:ed)?|comment(?:ed)?|report(?:ed)?|provided?|appl(?:y|ied)|vouch(?:ed)?|confirm(?:ed)?|address(?:ed)?|touch(?:ed)?)\b|"
                     r"\bthere\s+is\s+no\b|\bwhere\s+(?:is|are|did)\b|\bwhere\s+(?=the\b)|\bwhere\W*$|\b(?:is|are)\s+(?:also\s+)?(?:needed|required|necessary|pending|left)\b|^no\b(?=.*\b(?:check|test|sheet)\b)|\bwithout\b(?=.*\b(?:check|test)\b)|\bincomplete\s+without\b")
_ADD = re.compile(r"\b(?:add|include|incorporate|insert|append|attach|put\s+in|bring\s+in)\b")
_ALSO = re.compile(r"\balso\b|\btoo\b|\bas\s+well\b")
_CHECK_WORD = re.compile(r"\b(?:checks?|tests?|testing|procedures?|reviews?|reconciliations?|verifications?|verify|audits?|tracing|vouching|sampling|recalculation|computations?|analysis|compliance)\b")
_NOT_A_CHECK = re.compile(r"\blessons?\b|\bmissing\s+(?:numbers?|vouchers?|invoices?|bills?|entr(?:y|ies)|sequence|cheques?|narrations?|gstins?)\b")

_CHECKS = (   # keys of full_review.CATALOGUE by the words an auditor uses for them; the first that fits wins
    ("gst_2b", r"\b(?:gstr?\s*-?\s*)?2\s?-?[ab]\b|\bpurchases?\s+registers?\s+(?:with|against|vs|and|to|reconciliation)\b|\bitc\s+reconciliation\b|\bgst\s+reconciliation\b"),
    ("gst_returns", r"\bgstr?\s*-?\s*1\b|\b(?:gstr?\s*-?\s*)?3\s?-?b\b|\bgst\s+returns?\b"),
    ("gst", r"\bgst\b|\bitc\b|\binput\s+(?:tax\s+)?credits?\b|\bblocked\s+credits?\b"),
    ("tds", r"\btds\b|\btax\s+deduct(?:ed|ion)(?:\s+at\s+source)?\b|\b194\s*-?\s*[achijq]\b"),
    ("cash", r"\b40\s*-?\s*a\b(?:\s*\(\s*3\s*\))?|\bcash\s+(?:payments?|expenses?|limits?|expenditure)\b"),
    ("payments", r"\b(?:paid|billed)\s+twice\b|\b(?:duplicate|double)\s+(?:payments?|bills?|invoices?|paid)\b"),
    ("trial balance", r"\btrial\s+balances?\b"),
    ("bank", r"\bbank\b(?:\s+(?:reconciliation|statements?|books?))?|\breconciliation\s+(?:of|with)\s+(?:the\s+)?bank\b"),
    ("payroll", r"\bpayroll\b|\bsalar(?:y|ies)\b|\bwages?\b|\be?pf\b|\besic?\b|\bprovident\s+fund\b|\bnet\s+pay\b|\bprofessional\s+tax\b"),
    ("depreciation", r"\bdepreciation\b|\bfixed\s+assets?(?:\s+registers?)?\b|\buseful\s+li(?:fe|ves)\b"),
    ("ratios", r"\bratios?\b(?:\s+analysis)?"), ("notes", r"\bnotes?\s+tracing\b|\btracing\s+(?:of\s+|to\s+)?(?:the\s+)?notes?\b|\bnotes?\b"),
    ("control", r"\bcontrol\s+totals?\b"), ("casting", r"\b(?:cast|casting|footing)\b|\bstatement\s+totals?\b|\btotals?\b"),
    ("analytical", r"\banalytical\b|\bvariance\b|\byear\s+on\s+year\b|\bfluctuations?\b|\bcomparison\s+with\s+(?:previous|last)\s+year\b|\bmovement\b"),
    ("sample", r"\bsampl(?:e|es|ing)\b"), ("unusual", r"\bunusual\b|\bround\s+(?:sums?|figures?|amounts?)\b|\bweekends?\b|\bbenford\w*|\boutliers?\b|\bsuspicious\b"),
    ("schedule", r"\bprepaid\b|\bprepayments?\b|\bdeferred\b|\bunexpired\b"), ("leases", r"\bleases?\b|\brou\b|\bright\s+of\s+use\b"),
    ("suppliers", r"\b(?:suppliers?|vendors?)\b"), ("invoice", r"\binvoices?\b|\bbills?\b"), ("loan", r"\bloans?\b|\bcovenants?\b|\bsanction\s+letters?\b"), ("clauses", r"\bagreements?\b|\bclauses?\b|\bcontracts?\b"),
    ("ledger", r"\bledgers?\b|\bcut\s*-?\s*off\b|\bnarrations?\b"), ("listing", r"\bage?ing\b|\blistings?\b|\bdebtors?\b|\bcreditors?\b|\breceivables?\b|\bpayables?\b|\bnegative\s+balances?\b"),
    ("agreement", r"\bbalances?\s+across\b|\btie\s*-?\s*out\b"), ("consistency", r"\barithmetic\b|\bduplicate\s+entr(?:y|ies)\b|\bsequence\b|\bmissing\s+numbers?\b"),
)

_UNDO = re.compile(r"^(?:(?:please|no|ok|sorry|now)\s+)*(?:undo|revert|roll\s*back|take\s+(?:it|that)\s+back|cancel\s+(?:that|it|this|the\s+(?:last|previous)\s+(?:change|correction))|restore|(?:change|put|set|make)\s+(?:it|that|this|everything)\s+(?:back|undo)|go\s+back)\b"
                   r"(?:\s+(?:it|that|this|make|undo|the|last|previous|change|changes|correction|one|please|to|as|was|before|earlier|version|how|what|had|been|workpaper|back))*\W*$")

_REMOVE = re.compile(r"\b(?:remove|delete|no|without|clear|drop|take\s+(?:off|out|away)|get\s+rid\s+of|not|unbold|unhide)\b")
_HEX = re.compile(r"(?<!\w)#?([0-9a-f]{6})\b(?=.*)|#([0-9a-f]{6})\b", re.I)
_COLOUR = re.compile(r"\b(?:(?P<shade>light|pale|dark|deep|sky|royal|bright|navy)\s*-?\s*)?(?P<name>" + "|".join(sorted(COLOURS, key=len, reverse=True)) + r")\b(?!\s+(?:flags?|money|chip|collar))")
_PARTS = (
    ("header", r"\b(?:table\s+|column\s+)?head(?:er|ing)s?\b|\bcolumn\s+(?:names?|titles?)\b|\b(?:top|first)\s+row\b"), ("title", r"\b(?:sheet\s+)?titles?\b"), ("totals", r"\b(?:grand\s+|sub\s*-?\s*)?totals?(?:\s+(?:rows?|lines?))?\b"),
    ("flagged", r"\b(?:differences?|exceptions?|mismatch(?:es)?|errors?|wrong\s+(?:ones|rows?|items?|figures?))\b(?!\s+(?:rows?\s+)?columns?\b)|\bflag(?:ged|s)?(?:\s+(?:rows?|lines?|items?|cells?))?\b|\bhighlighted(?:\s+(?:rows?|lines?|items?|cells?))?\b|\bexception\s+rows?\b"), ("tab", r"\btabs?\b"),
    ("figures", r"\b(?:figures?|amounts?|numbers?|values?|decimals?)\b"), ("text", r"\b(?:text|fonts?|letters?|words|writing|everything|contents?)\b"),
)
_NAMED_PART = re.compile(r"(?P<text>\b(?:text|fonts?|letters?|writing|words)\b(?:\s+colou?r)?(?:\s+(?:in|of|on|for|inside)\s+(?:the\s+|all\s+|every\s+|each\s+)*[\w@]+)?|\b(?:headers?|headings?|titles?|totals?|rows?|cells?|columns?|sheets?|tabs?)\s+(?:text|fonts?|letters?|writing|words)\b)"
                         r"|(?P<part>\b(?:headers?|headings?|titles?|sub\s*-?\s*totals?|totals?|rows?|cells?|columns?|sheets?|tabs?|exceptions?|differences?|figures?|amounts?|background|fill)\b)")
_FONT_COLOUR = re.compile(r"\b(?:text|fonts?|letters?|writing|words)\b")
_VAGUE_LOOK = re.compile(r"\b(?:format(?:ting)?|look(?:s|ing)?|layout|design|appearance|presentable|professional|neat(?:er)?|clean(?:er)?|beautiful|attractive|colou?rs?|colou?rful|style|font|size|header|heading)\b")
_COMPLAINT = re.compile(r"\b(?:wrong|incorrect|not\s+(?:correct|right|proper|good|ok|okay|nice|matching|what\s+i)|bad|poor|ugly|mistakes?|errors?|improve|better|fix|correct|change|modify|rectify|revise|redo|update)\b")
_POOR = re.compile(r"\b(?:bad(?!\s+(?:and\s+doubtful\s+)?debts?)|poor|ugly|messy|confusing|incomplete|unprofessional|not\s+(?:good|nice|proper|clear|readable|presentable|professional|complete|enough|satisf\w+))\b")
_PAPER = re.compile(r"\b(?:work\s*-?\s*papers?|working\s+papers?|workbooks?|excel|sheets?|pack|workings?|figures?|amounts?|rows?|columns?|cells?|tables?|numbers?)\b|@(?:row|cell|col)\d")
_POINTS = re.compile(r"\b(?:it|this|that|these|those|you|your)\b")
_NEW_WORK = re.compile(r"\b(?:(?:prepare|create|draft|generate)\b|new\s+(?:work\s*-?\s*paper|sheet|file|report)|(?:word|pdf|ppt|powerpoint|docx)\b)|\b(?:make|give|build)\s+(?:me\s+)?(?:(?:a|an|one|another)\s+(?:new\s+)?(?:\w+\s+){0,3}|(?:the\s+)?(?:(?!(?:the|this|that|your|my|our|same|whole|entire|all|a|an)\b)\w+\s+){1,3})(?:work\s*-?\s*papers?|working\s+papers?|reports?|schedules?|summary|letter|memo|presentation|deck|chart|graph)\b|\b(?:letter|report|memo|presentation|note)\b.*\bmake\s*$|\bsame\s+format\s+as\b|\b(?:previous|last)\s+year'?s?\s+format\b")
_ASKED_LAST = re.compile(r"\b(?:what|which|who|why|much|many)\b(?:\s+(?:is|are|check|make|in|also))*\W*$")   # "sabse bada party kaun hai", "sahi hai kya"
_QUESTION = re.compile(r"^(?:(?:please|and|so|but|ok)\s+)*(?:what|why|how|which|who|when|is|are|does|do|did|was|were|can\s+i|should\s+i|may\s+i|explain)\b")


def _telling(text: str) -> list[str]:
    """The words of a clause that name something: a party, an employee, a line of the accounts, a column."""
    text = re.sub(r"[@#]\w+", " ", text)
    return [w for w in (re.sub(r"['’]s$", "", w) for w in re.findall(r"[a-z0-9][a-z0-9&'’/.-]*[a-z0-9]|[a-z0-9]", text)) if w not in _EMPTY and not re.fullmatch(r"[\d.]+", w)]


_EMPTY = frozenset("""a an the this that these those it its is are was were be been being am i me my we our us you your he she they them their his her of in on at to for from by with within as per than and or but if so then also too only just please kindly can could would should shall will
may must do does did done has have had not no yes ok okay sorry hi hello sir madam there here now again still actually really instead insteadof place rather
wrong incorrect correct right error mistake typo misread mistyped change replace update revise amend edit modify fix rectify set make put enter write convert turn figure figures amount amounts number numbers value values shown shows show showing
sheet sheets tab tabs page row rows line lines column columns cell cells workpaper workpapers workbook excel file pack table paper rs inr rupees lakh lakhs crore crores against under given written wrote says say reads read which what where when one ones entry item against
it's that's kindly check see look need want dr cr debit credit recalculate recalculated recompute rework redo recheck recast rerun accordingly properly correctly typed type entered keyed appears appearing coming comes looks seems think guess believe mentioned printed picked taken mistakenly wrongly somehow""".split())


def sheets_named(text: str, sheets: Sequence[str]) -> list[str]:
    """The sheets a clause names: by the whole name, or by a telling part of it beside the word "sheet" or after "in"."""
    said = f" {' '.join(re.findall(r'[a-z0-9]+', text))} "
    whole = [s for s in sheets if f" {' '.join(re.findall(r'[a-z0-9]+', s.casefold()))} " in said]
    if whole:
        return [s for s in whole if not any(s != o and s.casefold() in o.casefold() for o in whole)]
    out = []
    for m in re.finditer(r"\b(?:in|on|of|from|under|to)\s+(?:the\s+)?((?:[a-z0-9-]+\s+){0,3}?[a-z0-9-]+)(?=\s+(?:sheet|tab|page|workpaper)\b|\s*(?:$|[,@#]|\brow\b|\bis\b|\bshould\b))|\b((?:[a-z0-9-]+\s+){0,2}[a-z0-9-]+)\s+(?:sheet|tab)\b", text):
        words = {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", m.group(1) or m.group(2)) if w not in _EMPTY}
        hits = [s for s in sheets if words and words & {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", s.casefold())}]
        best = max((len(words & {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", s.casefold())}) for s in hits), default=0)
        hits = [s for s in hits if len(words & {w.rstrip("s") for w in re.findall(r"[a-z0-9]+", s.casefold())}) == best]
        if len(hits) == 1 and hits[0] not in out:
            out.append(hits[0])
    if not out:   # "bank reconciliation" for the sheet called so in other words: "payroll", "gst credit"
        keys = {key for key, pattern in _CHECKS if re.search(pattern, text) and re.search(rf"(?:{pattern})\s+(?:sheet|tab)\b|\b(?:in|on)\s+(?:the\s+)?(?:{pattern})", text)}
        if len(keys) == 1:
            from .full_review import SHEET
            out = [s for s in sheets if s == SHEET[next(iter(keys))]]
    return out


# ------------------------------------------------------------------------------------------ one clause at a time

def _work(clause: str) -> bool:
    """A request to do or find something, in any order of words: "check the depreciation", "depreciation check karo"."""
    return bool(_STARTS_WORK.search(clause) or re.search(r"\b(?:check|verify|calculate|compare|reconcile|find|list|review)\s+make\b", clause) or _ASKED_LAST.search(clause))


def _figure(clause: str, taken: Taken, known: Known) -> Figure | Unclear | None:
    amounts = [int(n) for n in re.findall(r"#(\d+)", clause)]
    place = bool(_PLACE.search(clause) or re.search(r"@col\d", clause))
    wrong, should, instead = bool(_WRONG.search(clause)), bool(_SHOULD.search(clause)), bool(_INSTEAD.search(clause) or "insteadof" in clause)
    change = bool(_CHANGE.search(clause) and (place or _FIGURE_WORD.search(clause) or len(amounts) > 1))
    said_not = bool(re.search(r"#\d+\s*,?\s*#\d+\s+not\b(?!\s+#)|#\d+\s*,?\s*not\b(?:\s+done)?\s*,?\s*#\d+|\bnot\s+#\d+\s*,?\s*(?:but\s+|it\s+is\s+)?#\d+|#\d+\s*,?\s*(?:and\s+)?not\s+#\d+", clause))
    bare = bool(place and amounts and not _telling(re.sub(r"[=:]", " ", clause)))
    names = _telling(clause)
    held = bool(names) and all(len(w) < 3 or w in known.words or w.rstrip("s") in known.words for w in names) and any(len(w) > 1 for w in names)   # it only names things in the workbook
    named = wrong and not amounts and held and not _work(clause) and len(clause.split()) <= 15   # "Bharat's PF is wrong"
    change = change or held and len(amounts) == 1 and not taken.amounts[amounts[0]].year and bool(re.search(r"^(?:please\s+)?(?:make|set|put|change|correct|enter|write)\b|#\d+\s+(?:please\s+)?(?:make|set|put|enter|write)(?:\s+please)?\W*$", clause))   # "HPT106 ESI 129 kar do"
    if not (named or amounts and (should or change or instead or said_not or wrong or bare) or (wrong or should) and (place or re.search(r"\b(?:figure|amount|number|value)\b", clause)) and not amounts):
        return None
    if not place and (_work(clause) and not (amounts and (wrong or should or instead or said_not)) or len(clause.split()) > 30):
        return None
    near = re.search(rf"(?:{_SHOULD.pattern})(?:\s+[a-z']+){{0,3}}\s*[=:-]?\s*#", clause) or re.search(r"#\d+[^#]*\bshould\s+(?:be|read|say|show|have\s+been)\b", clause)
    if len(amounts) == 1 and not (place or change or instead or said_not) and (should and not wrong and not near):   # "trips above 300 km must have a second driver" is a rule, not a figure
        return None
    old = new = None
    if len(amounts) >= 2:
        order: list[tuple[str, str]] = [   # (pattern, which of its two numbers is the new one)
            (r"\b(?:is|was|are)\s+(?:actually\s+)?#(\d+)[^#]*\b(?:you|it|sheet|workpaper|row|but)\b[^#]*\b(?:put|typed|written|wrote|entered|shown|shows?|showing|taken|took|used|say|says|have)\b[^#]*#(\d+)", "first"),   # "net pay is 49,600, you have put 47,020"
            (r"\b(?:should|must|correct|to|is|be)\b[^#]*#(\d+)\s*,?\s*(?:and\s+)?not\s+#(\d+)", "first"), (r"#(\d+)\s*,?\s*(?:and\s+)?not(?:\s+done)?\s+#(\d+)", "second" if taken.roman or re.search(r"#\d+\s+not\s+#\d+[^#]*\bshould\b", clause) else "first"),
            (r"#(\d+)\s*(?:is\s+)?(?:not\b(?:\s+done)?|wrong|incorrect)[^#]*#(\d+)", "second"), (r"#(\d+)\s*,?\s*#(\d+)\s+not\b(?!\s+#)", "first"), (r"\bnot\s+#(\d+)[^#]*#(\d+)", "second"), (r"\binstead\s*of\s+#(\d+)[^#]*#(\d+)", "second"), (r"\bin\s+place\s+of\s+#(\d+)[^#]*#(\d+)", "second"),
            (r"#(\d+)\s+insteadof\s+#(\d+)", "second"), (r"#(\d+)\s*,?\s*(?:instead\s*of|in\s+place\s+of|rather\s+than|(?:and\s+)?not)\s+#(\d+)", "first"),
            (r"#(\d+)[^#]*\b(?:should|must|has\s+to|needs?\s+to|to|with|by|into|as|correct)\b[^#]*#(\d+)", "second"), (r"\b(?:should|must|correct|to)\b[^#]*#(\d+)[^#]*#(\d+)", "first")]
        for pattern, which in order:
            m = re.search(pattern, clause)
            if m:
                a, b = taken.amounts[int(m.group(1))], taken.amounts[int(m.group(2))]
                new, old = (b, a) if which == "second" else (a, b)
                break
        else:
            old, new = taken.amounts[amounts[0]], taken.amounts[amounts[1]]
    elif amounts:
        only = taken.amounts[amounts[0]]
        if wrong and not should and not re.search(r"\b(?:it\s+is|is\s+actually|to|=|:)\s*#", clause) and re.search(r"#\d+[^#]*\b(?:wrong|incorrect|not\s+correct)|\b(?:wrong|incorrect)\b[^#]*\b(?:shows?|says?|of)\b[^#]*#", clause):
            old = only
        elif place or should or change or instead or re.search(r"(?:\b(?:it\s+is|is\s+actually|actually|actual|correct(?:\s+\w+){0,2}|to|is|(?:make|put|write|enter|use|take|keep)(?:\s+(?:it|this|that))?)|[=:,])\s*#", clause):
            new = only
        else:   # "does not agree by 12,345", "wrong on asset 7"
            return None
    rows = [taken.rows[int(n)] for n in re.findall(r"@row(\d+)", clause)]
    cells = [taken.cells[int(n)] for n in re.findall(r"@cell(\d+)", clause)]
    columns = [taken.columns[int(n)] for n in re.findall(r"@col(\d+)", clause)]
    if len(rows) > 1 and new is not None:
        return Unclear(clause, f"You name {len(rows)} rows but one figure. Which row should be {_shown(new.value)}?", [f"Row {r}" for r in rows], "target", Figure(clause, new.value, None, sheets=sheets_named(clause, known.sheets), scale=new.scale, signed=new.signed), [{"row": r} for r in rows])
    found = Figure(clause, new.value if new else None, old.value if old else None, rows[0] if rows else None, cells[0] if cells else "", columns[0] if columns else "", sheets_named(clause, known.sheets), scale=new.scale if new else 0.0, signed=bool(new and new.signed), percent=bool((new or old) and (new or old).percent))  # type: ignore[union-attr]
    rest = clause
    for sheet in found.sheets:
        rest = re.sub(r"\b" + r"[\s\W]+".join(map(re.escape, re.findall(r"[a-z0-9]+", sheet.casefold()))) + r"\b", " ", rest)
    found.clues = [*_telling(rest), *(w for n in re.findall(r"@q(\d+)", clause) for w in re.findall(r"[a-z0-9]+", taken.quotes[int(n)].casefold()))]
    if not (place or found.clues or old is not None or found.sheets or _FIGURE_WORD.search(clause) or should and _POINTS.search(clause)):
        return None
    return found


def _shown(value: float) -> str:
    """4,52,000 or 4,52,000.50: grouped the Indian way, as the user writes it."""
    whole, _, paise = f"{abs(value):.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    grouped = re.sub(r"(?<=\d)(?=(?:\d\d)+$)", ",", head) + "," + tail if head else tail
    return ("-" if value < 0 else "") + grouped + ("" if paise == "00" else f".{paise}")


shown = _shown


def named_checks(phrase: str) -> tuple[list[str], str]:
    """(keys of the checks a phrase names, words left that no check of the program is about: "gratuity")."""
    from .full_review import CATALOGUE
    keys: list[str] = []
    left = phrase
    for key, pattern in _CHECKS:
        if re.search(pattern, left):
            keys.append(key)
            left = re.sub(pattern, " ", left)
    told = {w.rstrip("s") for key, sheet, what, needs in CATALOGUE if key in keys for w in re.findall(r"[a-z]+", f"{sheet} {what} {needs}".casefold())}
    rest = [w for w in _telling(_CHECK_WORD.sub(" ", left)) if w.rstrip("s") not in told and w not in ("of", "work", "part", "section", "register", "statement", "proper", "properly", "full", "complete", "all", "your", "any", "important", "audit", "auditing", "done", "separate", "new", "another", "more", "list", "calculation", "completely", "whole", "missing")]
    return keys, " ".join(rest)


def _checks(clause: str, taken: Taken, known: Known) -> list[Check | Unclear]:
    missed, add, also = _MISSED.search(clause), _ADD.search(clause), _ALSO.search(clause)
    if _NOT_A_CHECK.search(clause) and not _CHECK_WORD.search(clause) and not re.search(r"\byou\b", clause):
        return []
    signal = missed or add or (also if _CHECK_WORD.search(clause) else None)
    asked_for = _work(clause)          # "also check payroll" may be a request of its own; "and also the payroll check" belongs to the workpaper
    if not signal or len(clause.split()) > (30 if missed else 12) or not missed and (re.search(r"\b(?:how|which|why|who|what|much|tell|list)\b", clause)):
        return []
    phrase = clause
    for pattern in (_MISSED, _ADD, _ALSO):
        phrase = pattern.sub(" ", phrase)
    phrase = re.sub(r"@q(\d+)", lambda m: taken.quotes[int(m.group(1))].casefold(), phrase)
    phrase = re.sub(r"\b(?:to|in|into|from|on)\s+(?:the\s+|this\s+|my\s+|your\s+|same\s+)?(?:work\s*-?\s*papers?|working\s+papers?|workbook|excel|pack|file|sheet|it|this)\b", " ", phrase)
    strong = bool(_CHECK_WORD.search(phrase)) or bool(re.search(r"\b(?:sheet|schedule|working|workings|part|reporting|disclosures?|confirmations?|certificates?|memo|note|assessments?|evaluations?|observations?|enquir(?:y|ies)|inquir(?:y|ies))\b", phrase))
    from audit_agent.agent.request_reader import AREAS
    out: list[Check | Unclear] = []
    pieces = [p for p in re.split(r"\s*(?:,|\band\b|&|\bplus\b|\bor\b)\s*", phrase) if _telling(_CHECK_WORD.sub(" ", p)) or named_checks(p)[0]]
    for piece in pieces:
        keys, left = named_checks(piece)
        name = " ".join(w for w in re.sub(r"[@#]\w+|[?!.:]+(?=\s|$)", " ", piece).split() if w not in ("the", "a", "an", "you", "have", "has", "did", "to", "do", "please", "we", "i", "want", "need", "make", "your", "my", "for", "is", "are", "was", "been", "but", "so", "also", "check", "checks", "test", "tests", "procedure", "procedures", "sheet", "of", "in", "this", "it")) or piece
        subject = strong or bool(set(left.split()) & set(AREAS))
        if keys and not left:
            out.append(Check(clause, name, keys, soft=not missed and not add and asked_for))
        elif left and subject and (missed or strong):
            out.append(Check(clause, name, [], soft=not missed and not add and asked_for))
        elif left and missed and len(left.split()) <= 5 and not _PLACE.search(clause) and (re.search(r"\byou\b", clause) or len(clause.split()) <= 7):
            out.append(Unclear(clause, f"Is “{name}” a check I should add?", ["Yes, add it", "No"], "yes", Check(clause, name, []), [{}, None]))
        elif missed and re.search(r"\byou\b", clause) or missed and len(clause.split()) <= 6 and not _PLACE.search(clause):
            out.append(Unclear(clause, "Which check did I miss? Name it, for example “payroll” or “GST credit”.", [], "check"))
    if not pieces and missed and (strong or re.search(r"\byou\b", clause)) and not re.search(r"#\d|@", clause):
        out.append(Unclear(clause, "Which check did I miss? Name it, for example “payroll” or “GST credit”.", [], "check"))
    return out


def _colour(clause: str) -> tuple[str, str] | None:
    """(hex, name) of the colour a clause names."""
    code = re.search(r"#([0-9a-f]{6})\b", clause) or re.search(r"\b(?:hex|colou?r|code)\s*#?\s*([0-9a-f]{6})\b", clause)
    if code:
        return code.group(1).upper(), f"#{code.group(1).upper()}"
    found = list(_COLOUR.finditer(clause))
    if not found:
        return None
    m = found[-1] if re.search(r"\bfrom\b", clause) else found[0]
    if "instead of" in clause and len(found) > 1:
        m = next((x for x in found if not clause[:x.start()].rstrip().endswith("instead of")), m)
    name, shade = m.group("name"), m.group("shade") or ""
    if shade in ("light", "pale"):
        return LIGHT.get(name, COLOURS[name]), f"light {name}"
    if shade in ("dark", "deep", "navy"):
        return DARK.get(name, COLOURS[name]), f"dark {name}"
    if shade == "sky" and name == "blue":
        return "9DC3E6", "sky blue"
    if shade == "royal" and name == "blue":
        return "4169E1", "royal blue"
    return COLOURS[name], name


def _two_colours(clause: str) -> tuple[tuple[str, str], tuple[str, str]] | None:
    """(fill, text) when a clause gives a colour to each: "dark blue with white text", "blue background and yellow font"."""
    found = list(_COLOUR.finditer(clause))
    if len(found) != 2 or "instead of" in clause or re.search(r"\bfrom\b", clause):
        return None
    words = r"(?:text|fonts?|letters?|writing|words)"
    text = [m for m in found if re.match(rf"\s+(?:colou?r(?:ed)?\s+)?{words}\b", clause[m.end():])] or [m for m in found if re.search(rf"\b{words}\s+(?:colou?r\s+)?(?:(?:in|is|be|to|as|should\s+be|make|of)\s+)*$", clause[:m.start()])]
    if len(text) != 1:
        return None
    fill = next(m for m in found if m is not text[0])
    a, b = _colour(fill.group()), _colour(text[0].group())
    return (a, b) if a and b else None


def _of_the_text(clause: str) -> bool:
    """Whether the colour in a clause is for the letters: "the header text blue", but not "the header blue and the font Arial"."""
    colour = _COLOUR.search(clause)
    if colour is None or not _FONT_COLOUR.search(clause):
        return bool(_FONT_COLOUR.search(clause))
    named = [(m.start(), m.end(), m.lastgroup == "text") for m in _NAMED_PART.finditer(clause)]
    after = next((n for n in named if n[0] >= colour.end() and not clause[colour.end():n[0]].strip()), None)   # "blue text", "green header"
    before = [n for n in named if n[1] <= colour.start()]
    chosen = after or (before[-1] if before else next((n for n in named if n[0] >= colour.end()), None))
    return bool(chosen and chosen[2])


def _sample(clause: str, taken: Taken) -> Setting | None:
    """Another size for the audit sample: "make the sample size 40", "increase the sample to 40"."""
    amounts = re.findall(r"#(\d+)", clause)
    if len(amounts) != 1 or not re.search(r"\bsampl(?:e|es|ing)\b", clause) or not (_SHOULD.search(clause) or re.search(r"\b(?:change|make|set|use|increase|decrease|reduce|raise|keep|take|instead|size)\b", clause)):
        return None
    left = [w for w in _telling(clause) if w not in ("sample", "samples", "sampling", "size", "use", "increase", "decrease", "reduce", "raise", "keep", "take", "audit", "entries", "items", "vouchers", "transactions")]
    value = taken.amounts[int(amounts[0])].value
    return Setting(clause, "sample", f"sample size {value:.0f}") if not left and 1 <= value <= 5000 else None


def _looks(clause: str, taken: Taken, known: Known, before: list[Look]) -> list[Look] | Unclear | None:
    """The changes of the look a clause asks for. ``before``: those of the clause before it ("the header blue, and bold")."""
    raw = [taken.amounts[int(n)].value for n in re.findall(r"#(\d+)", clause)]
    sheets = sheets_named(clause, known.sheets)
    off = bool(_REMOVE.search(clause))
    wishes: list[tuple[str, Any, str]] = []      # (what to do, value, the part it goes to when none is named)
    colour = _colour(clause)
    adds = re.search(r"\b(?:add|insert|put|give|want|need)\b(?:\s+(?:a|an|one|the|new|extra|blank|empty|separate)\b)*\s+(?:(?P<a>[a-z@][\w@ /-]{1,40}?)\s+)?column\b(?:\s+(?:called|named|for|with|heading|titled|of)\s+(?:the\s+|heading\s+|name\s+)*(?P<b>[a-z@][\w@ /-]{1,40}))?", clause)
    rename = re.search(r"\b(?:rename|call|change\s+the\s+name\s+of|name)\b\s+(?:the\s+)?(?:sheet\s+|tab\s+)?(?P<old>.+?)\s+(?:sheet\s+|tab\s+)?(?:to|as|into)\s+(?P<new>.+)$", clause)
    if rename and sheets:
        new = re.sub(r"@q(\d+)", lambda m: taken.quotes[int(m.group(1))], rename.group("new")).strip(" .")
        return [Look("sheet", "rename", new if "@q" in rename.group("new") else new[:1].upper() + new[1:], sheets[:1], words=clause)]
    if adds and not off:
        name = re.sub(r"@q(\d+)", lambda m: taken.quotes[int(m.group(1))], (adds.group("b") or adds.group("a") or "").strip())
        name = re.sub(r"\s+(?:in|to|on|at)\s+.*$", "", name).strip()
        if name in ("", "new", "extra", "blank", "empty", "separate", "another"):
            return Unclear(clause, "What should the new column be called?", [], "column name", Look("sheet", "add column", None, sheets, words=clause))
        return [Look("sheet", "add column", name if any(ch.isupper() for ch in name) else name[:1].upper() + name[1:], sheets, words=clause)]
    if re.search(r"\bhighlight\b", clause) and not off:
        wishes.append(("fill", (colour or ("FFF2CC", "light yellow")), ""))
    elif colour and off and not re.search(r"\b(?:not|no)\s+(?:\w+\s+)?" + re.escape(colour[1].split()[-1]), clause) or re.search(r"\b(?:remove|clear|no|without)\b[^,]*\b(?:colou?rs?|fill|background|shading|highlight(?:ing|s)?)\b", clause):
        wishes.append(("fill", None, "flagged" if "highlight" in clause else ""))
    elif colour:
        both = _two_colours(clause)
        wishes += [("fill", both[0], ""), ("colour", both[1], "")] if both else [("colour*", colour, "")]
    if re.search(r"\bbold\b|\bunbold\b", clause):
        wishes.append(("bold", not off, ""))
    if re.search(r"\bitalics?\b", clause):
        wishes.append(("italic", not off, ""))
    if re.search(r"\bunderlin\w+\b", clause):
        wishes.append(("underline", not off, ""))
    font = next((FONTS[f] for f in sorted(FONTS, key=len, reverse=True) if re.search(rf"\b{f}\b", clause) and (f != "times" or re.search(r"\bfont\b|\btypeface\b", clause))), None)      # "quantity times rate"
    if font:
        wishes.append(("font", font, "text"))
        if raw and 5 <= raw[0] <= 72 and not re.search(r"\bsize\b", clause):   # "use Arial 11"
            wishes.append(("size", raw[0], "text"))
    seen = re.search(r"\b(?:text|contents?|words?|letters?|names?|headings?|headers?|columns?|figures?|amounts?|numbers?|cells?|sheets?)\b", clause) and not _CHECK_WORD.search(clause)
    width = bool(re.search(r"\b(?:wide|wider|widen|width|narrow|narrower)\b|\bauto\s*-?\s*fit\b|\bfit\s+(?:the\s+)?(?:text|contents?|columns?)\b|#{3,}", clause)
                 or seen and re.search(r"\b(?:is|are|gets?|getting|being|looks?|be)\s+cut(?:ting)?\b|\bcut\s+off\b|\btruncated\b|\bnot\s+(?:fully\s+)?visible\b", clause))   # not the cut-off of an audit
    if width:
        by: Any = raw[0] if raw and re.search(r"\bwidth\b|\bwide\b", clause) and 3 <= raw[0] <= 120 else "fit" if re.search(r"\bfit\b|\bcut\b|\btruncated\b|visible|#{3,}", clause) else "narrower" if re.search(r"\bnarrower\b|\btoo\s+wide\b|\b(?:make|need|want)\b[^,]*\bnarrow\b|\b(?:reduce|decrease|less)\b", clause) else "wider"
        wishes.append(("width", by, "column"))
    elif re.search(r"\bsize\b|\b(?:pt|points?|px)\b|\b(?:bigger|larger|smaller)\b|\b(?:increase|decrease|reduce)\b[^,]*\b(?:fonts?|text|letters?)\b|\b(?:fonts?|text|letters?|writing)\b[^,]*\btoo\s+(?:small|big|large|tiny)\b", clause):
        sized = next((n for n in raw if 5 <= n <= 72), None)
        if not (_part(clause) or _FONT_COLOUR.search(clause) or _VAGUE_LOOK.search(clause) or before or sheets or len(_telling(clause)) <= 1 and not _work(clause)):   # "the biggest party"
            return None
        if sized:
            wishes.append(("size", sized, "text"))
        elif re.search(r"\b(?:bigger|larger|increase|smaller|decrease|reduce)\b", clause):
            wishes.append(("size", "smaller" if re.search(r"\b(?:smaller|decrease|reduce)\b", clause) else "bigger", "text"))
        elif re.search(r"\btoo\s+(?:small|big|large|tiny)\b", clause):
            wishes.append(("size", "bigger" if re.search(r"\btoo\s+(?:small|tiny)\b", clause) else "smaller", "text"))
        elif re.search(r"\b(?:font|text)\b", clause):
            return Unclear(clause, "What size should the text be?", ["10", "11", "12", "14"], "size", Look(_part(clause) or "text", "size", None, sheets, words=clause), [{"value": n} for n in (10, 11, 12, 14)])
    if re.search(r"\b(?:un)?wrap(?:ped|ping)?\b", clause):
        wishes.append(("wrap", not off and "unwrap" not in clause, "text"))
    align = re.search(r"\b(left|right|centre|center|middle)\b", clause)
    if align and re.search(r"\balign\w*\b|\bjustif\w+\b|\bcent(?:re|er)d?\b", clause) or re.search(r"\bcent(?:red|ered)\b", clause):
        wishes.append(("align", "center" if not align or align.group(1) in ("centre", "center", "middle") else align.group(1), "text"))
    number: dict[str, Any] = {}
    if re.search(r"\bdecimals?\b|\bpaise\b|\bround(?:ed)?\s*(?:off|up|figures?|numbers?|to)?\b|\bwhole\s+(?:rupees?|numbers?)\b", clause):
        number["decimals"] = 0 if off or re.search(r"\b(?:zero|nil|no)\s+(?:decimals?|paise)", clause) or re.search(r"\bround|\bwhole\b", clause) and not raw else int(raw[0]) if raw and 0 <= raw[0] <= 6 else 1 if re.search(r"\bone\b", clause) else 2
    if re.search(r"\bindian\b|\blakhs?\s+(?:format|style|commas?|separat\w+|grouping|system)\b|\bcommas?\b|\bthousands?\s+separat\w+\b", clause):
        number["grouping"] = "none" if off and "comma" in clause else "western" if re.search(r"\b(?:western|international|million)\b", clause) else "indian"
    if re.search(r"\brupees?\s+(?:sign|symbol)\b|₹|\bcurrency\s+(?:sign|symbol|format)\b", clause):
        number["symbol"] = "" if off else "₹"
    if re.search(r"\bbrackets?\b|\bparenthes[ie]s\b", clause):
        number["negative"] = "minus" if off else "brackets"
    elif re.search(r"\bminus\b", clause):
        number["negative"] = "minus"
    if number:
        wishes.append(("number", number, "figures"))
    elif re.search(r"\b(?:in|into|to)\s+(?:rs\.?\s+|rupees\s+)?(?:lakhs?|crores?|millions?|thousands?)\b", clause) and not raw and re.search(r"\b(?:show|make|change|convert|present|display|figures?|amounts?|numbers?|values?|want|need|give)\b", clause):
        return Unclear(clause, "Excel cannot show lakhs or crores without changing the figures themselves. Shall I group them the Indian way instead (4,52,000)?", ["Yes, use Indian commas", "No, leave them"], "yes", Look("figures", "number", {"grouping": "indian"}, sheets, words=clause), [{}, None])
    if re.search(r"\bborders?\b|\boutlines?\b", clause):
        wishes.append(("borders", not off, "table"))
    if re.search(r"\bgrid\s*-?\s*lines?\b", clause):
        wishes.append(("gridlines", not off, "sheet"))
    if re.search(r"\b(?:un)?fr(?:ee|o)ze?n?\b", clause):
        wishes.append(("freeze", not off and "unfreeze" not in clause, "sheet"))
    if re.search(r"\bfilters?\b", clause):
        wishes.append(("filter", not off, "sheet"))
    page = re.search(r"\b(landscape|portrait)\b", clause)
    if page:
        wishes.append(("page", page.group(1), "sheet"))
    hide = re.search(r"\b(hide|unhide|remove|delete|drop)\b", clause)
    if hide and not wishes and (re.search(r"\b(?:sheet|tab|column)\b", clause) or sheets):
        column = re.search(r"\bcolumns?\b", clause)
        if column or sheets:
            wishes.append(("hide", hide.group(1) != "unhide", "column" if column else "sheet"))
    if not wishes:
        return None
    part = _part(clause)
    at = ""
    marks = {"row": [str(taken.rows[int(n)]) for n in re.findall(r"@row(\d+)", clause)], "cell": [taken.cells[int(n)] for n in re.findall(r"@cell(\d+)", clause)], "column": [taken.columns[int(n)] for n in re.findall(r"@col(\d+)", clause)]}
    for kind, places in marks.items():
        if places:
            part, at = kind, ",".join(places)
    heading = re.search(r"\b((?:[a-z0-9@%'-]+\s+){1,4})columns?\b|\bcolumns?\s+(?:called\s+|named\s+|of\s+)?((?:[a-z0-9@%'-]+\s*){1,4})", clause)
    if not at and heading and part in ("", "text", "figures", "totals"):
        words = [w for w in _telling(re.sub(r"@q(\d+)", lambda m: taken.quotes[int(m.group(1))].casefold(), heading.group(1) or heading.group(2) or "")) if w not in ("all", "every", "each", "bold", "wider", "wide", "narrow", "narrower", "width", "bigger", "smaller", "fit", "align", "center", "centre", "left", "hide", "remove", "delete", "unhide", "size", "highlight", "total") and w not in COLOURS]
        if words:
            part, at = "column", " ".join(words)
    out: list[Look] = []
    for do, value, usual in wishes:
        where = part or (before[-1].part if before and usual in ("", "text") else usual)
        where_at = at or (before[-1].at if before and not part else "")
        if do == "colour*":
            words_only = _of_the_text(clause) and not re.search(r"\bbackground\b|\bfill\b", clause)
            if words_only and part in ("", "text") and before and not re.search(r"\b(?:all|everything|whole|entire)\b", clause):
                where, where_at = before[-1].part, before[-1].at   # "the header blue and the text white"
            do = "colour" if words_only or where in ("title", "totals", "figures", "text") and not re.search(r"\bbackground\b|\bfill\b|\bhighlight\b", clause) else "fill"
        if not where:
            what = f"{value[1]}" if isinstance(value, tuple) else {"bold": "bold", "italic": "in italics", "underline": "underlined"}.get(do, "changed")
            return Unclear(clause, f"What should be {what}: the header rows, the titles or all the text?", ["The header rows", "The titles", "All the text"], "part", Look("", "fill" if do == "colour*" else do, value, sheets, words=clause),
                           [{"part": "header"}, {"part": "title", **({"do": "colour"} if do == "colour*" else {})}, {"part": "text", **({"do": "colour"} if do == "colour*" else {})}])
        if do in ("wrap", "align", "size", "font") and where in ("tab", "sheet"):
            where = "text"
        if do == "width":
            where = "column"
        if do == "hide":
            where = usual
        if do in ("borders", "gridlines", "freeze", "filter", "page"):
            where = usual
        out.append(Look(where, do, value, sheets or (before[-1].sheets if before else []), where_at, clause))
    return out


def _part(clause: str) -> str:
    found = [(m.start(), part) for part, pattern in _PARTS for m in [re.search(pattern, clause)] if m]
    if not found:
        return ""
    named = [p for _, p in sorted(found)]
    strong = [p for p in named if p not in ("text", "figures")]
    return strong[0] if strong else named[0]


_FIELDS = (("client", r"(?:client|company|entity|party|firm)(?:'s)?\s+name|name\s+of\s+(?:the\s+)?(?:client|company|entity)|\bclient\s+(?:is|should|must)\b|^client\b"), ("period", r"\bperiod\b|\bfinancial\s+year\b"),
           ("prepared", r"\bprepared\s+by\b|\bpreparer(?:'s)?(?:\s+name)?\b"), ("reviewed", r"\breviewed\s+by\b|\breviewer(?:'s)?(?:\s+name)?\b"))


def _wording(original: str, clause: str, taken: Taken) -> Wording | Unclear | None:
    """A name that is wrong: "client name should be Shree Traders", "prepared by Ritesh", “Ramesh” should be “Rajesh”."""
    if re.search(r"#\d", clause) and not re.search(r"\bperiod\b|\bfinancial\s+year\b", clause):
        return None
    marks = re.findall(r"@q(\d+)", clause)
    if len(marks) >= 2 and (_SHOULD.search(clause) or _CHANGE.search(clause) or _INSTEAD.search(clause)):
        a, b = taken.quotes[int(marks[0])], taken.quotes[int(marks[1])]
        first = bool(re.search(r"@q\d+\s*(?:instead\s*of|in\s+place\s+of|and\s+not|not)\s*@q", clause))
        return Wording(clause, "text", a if first else b, b if first else a)
    for what, pattern in _FIELDS:
        if not re.search(pattern, clause):
            continue
        said = re.search(r"\b[Cc]lient\s+is\s+(?P<new>[A-Z][^\n;]{2,80}?),?\s+(?:and\s+)?not\s+[A-Z]", original) if what == "client" else None
        if said:   # "client is Himadri Tools LLP not Himadri Precision"
            return Wording(clause, what, said.group("new").strip(" .\"'“”"))
        signal = _WRONG.search(clause) or _SHOULD.search(clause) or _CHANGE.search(clause) or what in ("prepared", "reviewed") and not _QUESTION.search(clause)
        if not signal:
            continue
        if marks:
            return Wording(clause, what, taken.quotes[int(marks[-1])])
        m = re.search(r"(?:\bshould\s+(?:be|read|say)|\bmust\s+be|\bto\s+be|\bho+na\s+cha\w+|\bcorrect\s+(?:name|period|one)\s+is|\bit\s+is|\b(?:change|correct|update|set|replace|make|put|write|add)\b.*?\b(?:to|as|with|:|=)|\b(?:by|name|period)\s*(?:is|:|=|as|-))\s+(?!wrong\b|incorrect\b|not\b)(?P<new>[^\n;]{2,100})$", original, re.I)
        if not m and what in ("prepared", "reviewed"):
            m = re.search(rf"\b(?:{what}\s+by|{what[:-1]}r)(?:'s)?(?:\s+name)?\s*(?:is|:|=|-)?\s+(?P<new>[^\n;,]{{2,60}})", original, re.I)
        text = re.sub(r"\s+(?:please|pls|kar\s*do|karo|kijiye|hona\s+cha\w+)\W*$", "", m.group("new").strip(" .\"'“”"), flags=re.I) if m else ""
        if text and not re.fullmatch(r"(?:wrong|incorrect|not\s+\w+)", text, re.I):
            return Wording(clause, what, text)
        named = {"client": "the client's name", "period": "the period", "prepared": "the preparer's name", "reviewed": "the reviewer's name"}[what]
        return Unclear(clause, f"What should {named} be?", [], "name", Wording(clause, what, ""))
    return None


# ------------------------------------------------------------------------------------------ the whole message

_SPLIT = re.compile(r"(\s*(?:;+|\n+|(?<!\brs)(?<!\bno)\.(?=\s|$)|,(?!\d)|\band\b|\bbut\b|\bplus\b|\bthen\b)\s*)")
Wish = Any


def _stands_alone(piece: str) -> str:
    """Whether a piece of a message is a wish of its own, and of which kind."""
    if not re.search(r"#\d", piece) and any(re.match(rf"(?:(?:please|also|now|the|and|make|change|set|put|correct|write|add|enter)\s+)*(?:{pattern})", piece) for _, pattern in _FIELDS) \
            and (re.match(r"(?:\w+\s+){0,3}(?:prepared|reviewed)\s+by\b|(?:\w+\s+){0,3}(?:preparer|reviewer)\b", piece) or _SHOULD.search(piece) or _WRONG.search(piece)):
        return "name"
    if _PLACE.search(piece) and (re.search(r"#\d", piece) or _WRONG.search(piece)) or re.search(r"#\d", piece) and _telling(piece) and (_SHOULD.search(piece) or _WRONG.search(piece)):
        return "figure"
    if _MISSED.search(piece) and _telling(_MISSED.sub(" ", piece)) or _ADD.search(piece) and _CHECK_WORD.search(piece):
        return "check"
    if (_part(piece) or _PLACE.search(piece) or re.search(r"\bcolumns?\b", piece)) and (_COLOUR.search(piece) or re.search(r"\b(?:bold|italics?|underlin\w+|bigger|smaller|wider|size|decimals?|borders?|hide|highlight|cent(?:re|er)d?)\b", piece)) and not re.search(r"#\d", piece.replace("size #", "").replace("width #", "")):
        return "look"
    return ""


def _complete(clause: str) -> bool:
    kind = _stands_alone(clause)
    return bool(kind) and not (kind == "figure" and not re.search(r"#\d", clause)) and not (kind == "figure" and len(re.findall(r"#\d", clause)) == 1 and _WRONG.search(clause) and not _SHOULD.search(clause))


def _clauses(text: str) -> list[str]:
    parts = _SPLIT.split(text)
    out = [parts[0]]
    for sep, piece in zip(parts[1::2], parts[2::2]):
        if piece.strip() and _stands_alone(piece) and _complete(out[-1]):
            out.append(piece)
        else:
            out[-1] += sep + piece
    return [c.strip(" ,.;") for c in out if c.strip(" ,.;")]


def is_question(message: str) -> bool:
    """Whether a message only asks something ("why is this so high?") and complains of nothing."""
    text = plain(message)
    return bool(_QUESTION.search(text)) and not (_MISSED.search(text) or _WRONG.search(text) or _SHOULD.search(text))


def telling(text: str) -> list[str]:
    """The words of a plain text that say something about a workbook."""
    return _telling(text)


def may_be_a_remark(message: str) -> bool:
    """Whether a message may be about the workpaper although no pattern fits; what it means can only be told with the words of the workbook."""
    text = plain(message)
    if re.search(r"\d\S*\s+(?:please\s+)?(?:make|set|put|enter|write)(?:\s+please)?\W*$|^(?:please\s+)?(?:make|set|put|change|correct|enter|write)\b[^\d]*\d", text) and len(text.split()) <= 15:
        return True   # "HPT106 ESI 129 kar do": a figure, if the workbook knows the names
    return len(text.split()) <= 25 and not message.strip().endswith("?") and not (_QUESTION.search(text) or _work(text) or _ANOTHER_THING.search(text)) \
        and bool(re.search(r"\d", text) or _WRONG.search(text) or _POOR.search(text) or _ABOUT_YOU.search(text) or _UNHAPPY.search(text))


_ANOTHER_THING = re.compile(r"^(?:(?:please|now|ok|okay|and|so|then|kindly)\s+)*(?:send|email|mail|download|open|upload|write|translate|continue|go|next|start|stop|use|take|treat|remember|learn|help|let|save|share|print|export|give|build|run|analy[sz]e|review|audit|read|extract|look|see|tick|vouch)\b|\b(?:thanks?|thank\s+you|hello|hi|namaste|good\s+(?:morning|evening|afternoon|night|work|job)|great|nice|perfect|excellent|well\s+done)\b")
_ABOUT_YOU = re.compile(r"\byou\s+(?:have|had|did|do|typed|put|wrote|gave|made|took|used|added|showed?|calculated|computed|picked|said|say|are|were|should|must|need|forgot|left|got|changed|did\s+not|wrongly)\b|\byour\s+(?:work|figures?|sheets?|totals?|workings?|checks?|calculations?|numbers?|report)\b")
_UNHAPPY = re.compile(r"\bsome\s*thing\s+(?:is|looks|seems|was|went)\b|\b(?:is|are|looks?|seems?)\s+(?:a\s+(?:bit|little)\s+)?off\b|\b(?:not\s+(?:really\s+|at\s+all\s+|very\s+)?(?:happy|satisfied|impressed|useful|helpful|convinced|sure|what|how|like|as\s+(?:i|per))|unhappy|disappoint\w+|useless|waste|do\s+not\s+(?:like|want|need|agree)|does\s+not\s+(?:look|make|seem|help|work)|hate|improve|better|fix|redo|revise|rework|doubt\w*|strange|odd|weird)\b")


def remarks(message: str, known: Known) -> list[Wish]:
    """What to make of a message about the workpaper that fits no pattern: a name in the workbook with a number is a figure to be asked about,
    any other remark on the work gets the one question. Empty for a question, a new request, or talk about something else."""
    taken = take(message, known.words)
    text, names = taken.text, _telling(taken.text)
    if not text or len(text.split()) > 25 or message.strip().endswith("?") or _QUESTION.search(text) or _work(text) or _NEW_WORK.search(text) or _ANOTHER_THING.search(text):
        return []
    held = [w for w in names if w in known.words or w.rstrip("s") in known.words]
    if len(taken.amounts) == 1 and not taken.amounts[0].percent and not taken.amounts[0].year and names and len(held) == len(names) and len(names) <= 8:
        one = taken.amounts[0]
        return [Figure(message.strip(), one.value, sheets=sheets_named(text, known.sheets), clues=names, scale=one.scale, signed=one.signed, unsure=True)]
    return [what_is_wrong(message)] if _ABOUT_YOU.search(text) or _UNHAPPY.search(text) or _WRONG.search(text) or _POOR.search(text) else []


def what_is_wrong(message: str) -> Unclear:
    """The question for a complaint that names nothing in the workbook."""
    return Unclear(message.strip(), "What should I change in the workpaper? For example “row 12 of Payroll should be 4,52,000”, “header blue” or “you missed the GST check”.")


def _as_typed(message: str, clause: str) -> str:
    """A part of a message with its capitals, which a name needs."""
    m = re.search(r"\W+".join(map(re.escape, re.findall(r"\w+", clause))), message, re.I)
    return m.group() if m else clause


_NAMES_SHEET = re.compile(
    r"(?:\b(?:is|iss|the|this)\s+)?\b(?:sheet|tab)\s+k[aie]\s+(?:naa?m|name)\s+(?:badal\s?kar\s+)?(?P<a>\S.*?)\s+(?:rakh\w*(?:\s+d\w+)?|kar\s?d\w+|kar\w*|do|dijiye)(?!\w)"
    r"|\b(?:re)?(?:name|call)\s+(?:the\s+|this\s+)?(?:sheet|tab)\s+(?:to\s+|as\s+)?(?P<b>\S.*?)(?=\s+(?:and|aur|then|&)\s|\s*[,.;]|\s*$)"
    r"|(?:इस\s+)?(?:शीट|टैब)\s+का\s+नाम\s+(?P<c>\S.*?)\s+(?:रख\S*(?:\s+द\S+)?|कर\S*(?:\s+द\S+)?|दो|दें)", re.I)
_NOT_THE_PAPER = ("Checks", "Index", "Not done and why", "Revision log")


def _named_sheet(message: str, known: Known) -> tuple[list[Wish], str]:
    """"Sheet ka naam Wrong levy rakh do aur header hara karo": the new name, whatever words it is made of, and the rest of the message."""
    said = _NAMES_SHEET.search(message)
    main = [s for s in known.sheets if s not in _NOT_THE_PAPER]
    if said is None or len(main) != 1:
        return [], message
    name = next(x for x in said.groups() if x).strip(" \"'“”‘’")
    if not name or len(name) > 31 or re.search(r"[\[\]:*?/\\]", name) or re.fullmatch(r"(?:kya|what|something|better|proper|new|naya)(?:\s.*)?", name, re.I):
        return [], message
    rest = re.sub(r"^\s*(?:and|aur|then|&|,|और|तथा)\s+|\s+(?:and|aur|then|&|,|और|तथा)\s*$", "", f"{message[:said.start()].strip()} {message[said.end():].strip()}".strip(" ,.;")).strip(" ,.;")
    return [Look("sheet", "rename", name, main, words=message.strip())], rest


def read(message: str, known: Known) -> list[Wish]:
    """The corrections a message asks for, in its order; an empty list when it is not about the workpaper."""
    renamed, rest = _named_sheet(message, known)
    if renamed:
        more = read(rest, known) if rest else []
        if rest and not more:                            # the rest is work for the planner, and so is the name with it
            return []
        for one in more:
            one.words = message.strip()
        return [*renamed, *more]
    said, message = message, without_numbered_names(message, known)
    taken = take(message, known.words)
    if not taken.text:
        return []
    named_file = next((f for f in known.files if f.casefold() in message.casefold()), "")
    if named_file:   # "row 12 of trial_balance.xlsx": a place in the client's file, not in the workpaper
        taken = take(re.sub(re.escape(named_file), " ", message, flags=re.I), known.words)
    if _UNDO.search(taken.text):
        return [Undo(message.strip())]
    out: list[Wish] = []
    looks: list[Look] = []
    clauses = _clauses(taken.text)
    for clause in clauses:
        found: list[Wish] = []
        named = _sample(clause, taken) or _wording(message if len(clauses) == 1 else _as_typed(message, clause), clause, taken)
        if named:
            found = [named]
        elif not _NEW_WORK.search(clause):
            look = None if re.search(r"#\d", clause) and (_SHOULD.search(clause) or _WRONG.search(clause)) and not re.search(r"\b(?:size|width|font|decimals?|pt|px)\b", clause) else _looks(clause, taken, known, looks)
            question = bool(_QUESTION.search(clause)) and not _MISSED.search(clause)
            if look and not question:
                found = look if isinstance(look, list) else [look]
                looks = [x for x in found if isinstance(x, Look)] or looks
            else:
                figure = None if question and not _WRONG.search(clause) else _figure(clause, taken, known)
                found = [figure] if figure else list(_checks(clause, taken, known))
        if not found and not _NEW_WORK.search(clause):
            unsure = _unsure(clause, len(taken.text.split()))
            found = [unsure] if unsure else []
        out += found
    for one in out:
        if isinstance(one, Figure):
            one.file = named_file
        one.words = said.strip()
        if isinstance(one, Unclear) and one.held is not None:
            one.held.words = said.strip()
    return out


def _unsure(clause: str, length: int) -> Unclear | None:
    """A complaint about the workpaper that does not say what to do."""
    if _QUESTION.search(clause) or length > 25 or _work(clause):
        return None
    paper, points = bool(_PAPER.search(clause)), bool(_POINTS.search(clause))
    rest = [w for w in _telling(clause) if not _COMPLAINT.search(w) and not _VAGUE_LOOK.search(w) and w not in ("good", "nice", "more", "little", "bit", "very", "properly", "proper", "better", "like", "thing", "things", "something", "again", "all", "some", "many", "few", "lot", "still", "completely", "totally", "whole", "client", "report", "reports", "document", "output", "result", "results", "messy", "confusing", "unclear", "hard", "difficult", "understand")]
    if rest:
        return None
    if _VAGUE_LOOK.search(clause) and (_COMPLAINT.search(clause) or re.search(r"\b(?:make|give|want|need)\b", clause)) and (paper or points or length <= 6):
        return Unclear(clause, "What should I change in the look? For example “header blue”, “totals bold”, “wider columns” or “no decimals”.", ["Header blue", "Totals bold", "Wider columns", "No decimals"])
    if _COMPLAINT.search(clause) and (paper or points or length <= 3 and plain(clause).strip(" .!") not in ("correct", "update", "change", "to be updated")):
        return Unclear(clause, "What should I change? For example “row 12 of Payroll should be 4,52,000”, “header blue” or “you missed the GST check”.")
    return None


_ORDINALS = {"first": 0, "1st": 0, "one": 0, "1": 0, "a": 0, "second": 1, "2nd": 1, "two": 1, "2": 1, "b": 1, "third": 2, "3rd": 2, "three": 2, "3": 2, "c": 2, "fourth": 3, "4th": 3, "four": 3, "4": 3, "d": 3, "last": -1}


def chosen(answer: str, options: Sequence[str]) -> int | None:
    """Which of the options an answer picks: its text, its place in the list, or the one that holds all its words."""
    said = plain(answer).strip(" .!")
    said = {"haan": "yes", "han": "yes", "haa": "yes", "ha": "yes", "y": "yes", "yep": "yes", "yeah": "yes", "ok": "yes", "okay": "yes", "sure": "yes", "nahi": "no", "not": "no", "nope": "no", "n": "no"}.get(said, said)
    texts = [plain(o).strip(" .!") for o in options]
    if said in texts:
        return texts.index(said)
    short = re.sub(r"^(?:the\s+|option\s+|number\s+|no\s+)+|\s+(?:one|option|please)$", "", said)
    if short in _ORDINALS and options and -1 <= _ORDINALS[short] < len(options):
        return _ORDINALS[short] % len(options)
    words = set(re.findall(r"[a-z0-9]+", said)) - _EMPTY
    hits = [n for n, t in enumerate(texts) if words and words <= set(re.findall(r"[a-z0-9]+", t))]
    return hits[0] if len(hits) == 1 else None


_DROP = re.compile(r"(?:no|nothing|none(?:\s+of\s+(?:these|them))?|cancel(?:\s+(?:it|that))?|leave(?:\s+(?:it|them|that))?|never\s*mind|forget(?:\s+it)?|skip(?:\s+it)?|stop|not\s+needed)(?:\s+(?:thanks?|please|as\s+is))?")


def let_go(message: str) -> bool:
    """Whether the user drops what was asked or left open ("forget it", "no, thanks"), as typed or with its spelling put right."""
    return any(_DROP.fullmatch(words.casefold().strip(" .!")) for words in (message, plain(message)))


def to_data(wish: Any) -> dict[str, Any]:
    """A wish as plain data, to be kept with the conversation while its question waits for an answer."""
    data = {f.name: getattr(wish, f.name) for f in fields(wish)}
    if data.get("held") is not None:
        data["held"] = to_data(data["held"])
    return {"type": type(wish).__name__, **data}


def from_data(data: dict[str, Any]) -> Any:
    kinds = {c.__name__: c for c in (Look, Figure, Check, Wording, Undo, Unclear, Setting, Change)}
    values = {k: v for k, v in data.items() if k != "type"}
    if values.get("held") is not None:
        values["held"] = from_data(values["held"])
    return kinds[data["type"]](**values)


def complete(asked: Unclear, message: str, known: Known) -> list[Wish] | None:
    """The wish a question was about, with the answer to it. An empty list when the user drops it; None when the message is no answer."""
    held = replace(asked.held) if asked.held is not None else None
    if isinstance(held, Change) and held.asked:            # which rows, or whether they are to go: read where the plan is changed
        return [] if let_go(message) else [replace(held, asked={**held.asked, "answer": message.strip()})]
    if isinstance(held, Figure) and asked.lacks == "grounds":
        from . import grounds
        return grounds.answered(held, message, known)
    n = chosen(message, asked.options)
    if asked.lacks in ("term", "ends"):                      # "it was made for 6 months", "1 Oct 2025 to 1 Apr 2026"; the balance sheet date
        from audit_agent.genesis import cash_class
        if asked.lacks == "ends":
            day = cash_class.year_end_said(message)
            return [Change(asked.words, f"the period ends on {day:%d-%m-%Y}", asked={"year_end": day.isoformat()})] if day else [] if let_go(message) else None
        meant = cash_class.option(message, asked.options) if n is None else n
        if isinstance(meant, str):
            return [replace(asked, question=meant)]
        n = meant
    if n is None and asked.choices and len(asked.options) == 2:      # "yes, it is part of our cash management": the answer, and why
        n = chosen(re.split(rf"[,.;:]|\s+(?:{JOINS})\s+", message.strip(), maxsplit=1)[0], asked.options)
    if n is not None and asked.choices:
        if asked.choices[n] is None:
            return []
        return [replace(held, **asked.choices[n])] if held is not None else []
    if n is not None:
        return read(asked.options[n], known) or None
    if let_go(message):
        return []
    taken = take(message, known.words)
    wishes = read(message, known)
    solid = [w for w in wishes if not isinstance(w, Unclear)]
    if solid and not any(isinstance(w, Figure) for w in solid) or _QUESTION.search(taken.text) or len(taken.text.split()) > 25:
        return solid or None
    names = _telling(taken.text)
    if not solid and (_NEW_WORK.search(taken.text) or _work(taken.text) or _ANOTHER_THING.search(taken.text) and not taken.amounts or asked.lacks not in ("name", "check", "column name") and len(names) > 1 and 2 * sum(w in known.words or w.rstrip("s") in known.words for w in names) < len(names)):
        return None   # a request of its own, not the answer
    if isinstance(held, Figure):
        said = next((w for w in solid if isinstance(w, Figure)), None)
        only = taken.amounts[-1] if len(taken.amounts) == 1 else None
        if said is not None and said.new is None and only is not None and asked.lacks == "new":
            said.new = only.value
        if said is None:
            telling = [w for w in _telling(taken.text) if w in known.words or w.rstrip("s") in known.words]
            bare = [s for s in known.sheets if plain(s) == taken.text.strip(" .")]
            if not (taken.rows or taken.cells or taken.columns or bare or telling or only):
                return None
            said = Figure(message, only.value if only else None, None, taken.rows[0] if taken.rows else None, taken.cells[0] if taken.cells else "", taken.columns[0] if taken.columns else "",
                          bare or sheets_named(taken.text, known.sheets), [] if bare else telling, only.scale if only else 0.0, bool(only and only.signed), bool(only and only.percent))
        elif len(solid) > 1:
            return solid
        if said.new is not None and said.new != held.new and (said.row or said.cell or said.clues or said.file or said.sheets):   # a correction of its own
            return [said]
        for name in ("new", "old", "row", "cell", "column", "sheets"):
            if getattr(said, name) not in (None, "", []):
                setattr(held, name, getattr(said, name))
        if said.new is not None:
            held.scale, held.signed, held.percent = said.scale, said.signed, said.percent or held.percent
        held.clues = [*held.clues, *(c for c in said.clues if c not in held.clues)]
        if asked.lacks == "target" and (said.row or said.cell or said.clues or said.sheets):
            held.home = {}
        return [held]
    if solid:
        return solid
    if asked.lacks == "check":
        keys, left = named_checks(taken.text)
        return [Check(message, " ".join(_telling(taken.text)) or taken.text, keys if not left else [])] if keys or left else None
    if asked.lacks == "name" and isinstance(held, Wording):
        return [replace(held, new=message.strip(" .\"'“”"))]
    if isinstance(held, Look):
        if asked.lacks == "column name":
            return [replace(held, value=message.strip(" .\"'“”"))]
        if asked.lacks == "size" and taken.amounts:
            return [replace(held, value=taken.amounts[0].value)]
        if asked.lacks == "part" and _part(taken.text):
            return [replace(held, part=_part(taken.text))]
        sheets = [s for s in known.sheets if plain(s) == taken.text.strip(" .")] or sheets_named(taken.text, known.sheets)
        if asked.lacks == "target" and sheets:
            return [replace(held, sheets=sheets)]
    return None


def words_of(texts: Iterable[Any]) -> set[str]:
    """The words of the workbook, and its codes the way a message would be cut up ("HPT106", "FA-002")."""
    return {w for t in texts if isinstance(t, str) for w in (*re.findall(r"[a-z]{3,}", t.casefold()), *(re.findall(r"[a-z0-9]*[a-z][a-z0-9]*\d[a-z0-9]*|\d{2,}", t.casefold())))}
