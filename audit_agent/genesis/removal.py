"""Rows a message wants taken out: "remove the cash payments", "everything except Kiran", "5000 se kam wale hata do", "नकद को छोड़कर".

A choice and a removal look alike once the verb is lost: a list limited to "Mode = Cash" is what "remove the cash payments" must not give.
So the words that take rows out are read here, by themselves. ``phrases`` finds them, ``take`` turns what they speak of into tests on the
columns of the file and keeps them with the plan, ``into`` writes the opposite of these tests into the condition of a sheet, whatever the
model made of it, and ``kept`` compares every row of the finished table with them once more: no row that stands in it may meet one.
What the program cannot read by itself is put to the model as a plain question ("which rows are these?"), never as a question of direction.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from difflib import get_close_matches
from itertools import product
from typing import Any

import numpy as np

from audit_agent.genesis import wording
from audit_agent.genesis.evidence import Frame, idkey, says_no


# ---------------------------------------------------------------------------------------------- the words that take something out
def _told(text: str) -> set[tuple[str, ...]]:
    return {tuple(wording.split(p)) for p in text.split(",")}


_IMPERATIVE = "remove exclude drop omit skip ignore delete eliminate discard disregard".split()
_KEEP_OUT = "include show take count consider list want need add".split()
_AFTER = _told("""remove, exclude, drop, omit, skip, ignore, delete, eliminate, discard, disregard, removing, excluding, dropping, omitting, skipping, ignoring, deleting, discarding, disregarding, excl,
 leave out, leave off, leave aside, filter out, weed out, strike off, strike out, throw out, keep out, get rid of, leaving out, leaving aside, filtering out, keeping out, not including, not counting, not considering,
 except, except for, excepting, excpet, exept, excep, other than, othr than, apart from, aside from, barring, all but, with the exception of, but not""") | {(*no, w) for no in (("do", "not"), ("dont",), ("don", "'", "t"), ("don", "’", "t")) for w in _KEEP_OUT}
_LATER = _told("take out, take off, taking out")          # "take out a list" asks for one; said about a finished table it takes something from it
_PARTED = {"leave", "leaving", "filter", "keep", "keeping", "throw", "strike", "weed", "cut"}
_AWAY = {"out", "off", "aside"}
_DONE = _told("removed, excluded, dropped, omitted, skipped, ignored, deleted, discarded, left out, taken out, filtered out, kept out, left aside")
_NOT_WANTED = {(*a, *b) for a in _told("should not, shouldn t, must not, mustn t, not to, need not, not") for b in _told("be included, be shown, be counted, be considered, be listed, be taken, be there, appear, come, be in")}
_AUX = set("do de dena dijiye dijie dijiyega ke kar kr karke dein den diya jaye jaaye jae karo karna karein karen kijiye kijie kare karde kardo krdo kro दो दें दे देना दीजिए दीजिये कर के करके करो करें करना कीजिए जाए जाएं".split())
_TAKEN_OFF = set("""hata hatao hatado hataado hatake hatakar hatakr hatana hatane hataiye hataye hatwa hatwao hatvao htao hatado हटा हटाओ हटाएं हटाएँ हटाए हटाकर हटाइए हटाइये हटाना हटाके हटवा chhodkar chodkar chhodke chodke chhorkar chorkar
 chhodkr chodkr chhodo छोड़कर छोड़के छोडकर""".split())
_LEFT = {"chhod", "chod", "chhor", "chor", "छोड़", "छोड"}      # with "kar", "do": left aside
_FETCHED = set("nikal nikaal nikalo nikaalo nikalna nikaalna nikaliye nikaaliye nikalkar nikaalkar nikal nikaldo nikaaldo निकाल निकालो निकालें निकालना निकालिए निकालकर".split())      # "cash wale nikal do" may ask for them; "Kiran ko list se nikal do" takes Kiran out of it
_PLACE = set("list sheet table register report statement workpaper workbook paper isme ismein usme usmein is us inme inmein unme unmein yahan total सूची लिस्ट शीट टेबल रिपोर्ट इसमें उसमें इस उस इनमें यहां यहाँ".split())
_BESIDES = set("alawa alava ilawa elawa illawa siwa siva siwaye siwaay sivay siway atirikt अलावा अलावे सिवा सिवाय अतिरिक्त".split())
_NO = {"mat", "na", "naa", "nahi", "nahin", "nhi", "मत", "न", "ना", "नहीं"}
_TAKEN_IN = set("""lo lena le len lein lijiye dikhao dikhana dikhaye dikhaiye rakho rakhna rakhe rakhiye jodo jodna jode gino ginna gine dalo dalna daalo daalna likho likhna shamil include count add लो लें लेना लीजिए दिखाओ दिखाएं दिखाना रखो रखें रखना
 जोड़ो जोड़ें जोड़ना गिनो गिनें गिनना डालो डालें शामिल""".split())
_WANTED = {"chahiye", "chahie", "chaiye", "chahiyen", "चाहिए", "चाहिये"}
_NEVER = {"not", "dont", "don", "never", "without", "mat", "मत", "cannot", "t"}
_EASY = {"to", "please", "just", "ever", "any", "be"}
# where the words about the rows end and another order begins
_ORDERS = set("""show give make prepare sort sorted arrange arranged order ordered calculate compute tell then also while highlight group grouped split summarise summarize separately banao banado banaiye dikhao dikhado dikhaiye batao batado batana
 nikalo phir fir tab uske lagao sorting बनाओ बनाएं दिखाओ बताओ निकालो फिर then so keep mark""".split())
_STOP = set(";:?!|\n।()[]")
_SHORT = {"rs", "no", "nos", "ltd", "pvt", "co", "dr", "mr", "mrs", "ms", "st", "inc", "sl", "sr", "smt", "shri", "sri", "m", "s", "bros", "corp", "excl"}
_TOKEN = re.compile(rf"\d{{1,4}}[-/.]\d{{1,2}}[-/.]\d{{2,4}}|\d[\d,]*(?<!,)(?:\.\d+)?|{wording.LETTER}+|[^\s\w]|\n")


@dataclass(frozen=True)
class Phrase:
    """Words that take something out, with what they speak of."""
    words: str                                             # as the user wrote it: "remove the cash payments"
    text: str                                              # what is taken out: "the cash payments"
    at: int                                                # where ``text`` stands in the message
    behind: bool = False                                   # it stands before the verb, as in Hindi
    lacking: bool = False                                  # "without": a name after it is left out, a heading after it only says what a row lacks
    but: Phrase | None = None                              # "remove everything except Kiran": what is not to go


def _words(text: str) -> list[tuple[str, int, int]]:
    out = []
    for m in _TOKEN.finditer(text):
        w = m.group().casefold()
        if len(w) >= 5 and w.isascii() and w.isalpha() and (w,) not in _AFTER | _DONE and not w.endswith(("ed", "s")):      # "remvoe", "exlude"
            w = next((x for x in _IMPERATIVE if sorted(x) == sorted(w)), None) or next(iter(get_close_matches(w, _IMPERATIVE, 1, 0.84)), w)
        out.append((w, m.start(), m.end()))
    return out


def _longest(words: Sequence[str], at: int, of: Iterable[tuple[str, ...]]) -> int:
    return max((len(p) for p in of if tuple(words[at:at + len(p)]) == p), default=0)


def _ends(words: Sequence[tuple[str, int, int]], n: int) -> bool:
    """Whether a sentence or a clause ends at a sign."""
    w = words[n][0]
    if w == ".":
        return not (n and words[n - 1][0] in _SHORT and n + 1 < len(words))
    return w in _STOP


def _verb(words: Sequence[str], n: int, later: bool) -> tuple[str, int, int] | None:
    """(where the rows stand: after, behind or between, the first word of the verb, the word after its last one) for a verb that starts at a word."""
    w, before = words[n], words[max(0, n - 3):n]
    size = _longest(words, n, _AFTER) or (_longest(words, n, _LATER) if later else 0)
    if size:
        if before and (before[-1] in _NEVER or len(before) > 1 and before[-1] in _EASY and before[-2] in _NEVER) and words[n] != "except":      # "do not remove", "without leaving out"
            return None
        if w in ("drop", "skip") and (before and before[-1] in {"the", "a", "an", "any", "this", "that", "no", "of", "in", "price", "sales", "biggest", "largest", "big", "sharp", "highest", "sudden"} or words[n + 1:n + 2] and words[n + 1] in {"in", "of", "by", "down", "off", "between", "since"}):
            return None                                    # "the biggest drop in sales"
        end = n + size
        if size == 1 and w in _IMPERATIVE and words[end:end + 1] and words[end] in _AUX | {"ho", "hone"}:      # "cash wale remove kar do"
            while end < len(words) and words[end] in _AUX | {"ho", "hone"}:
                end += 1
            return "behind", n, end
        return "after", n, end
    if w == "without" and not (before and before[-1] in _NEVER):
        return "without", n, n + 1
    if size := _longest(words, n, _NOT_WANTED):
        return "behind", n, n + size
    if (size := _longest(words, n, _DONE)) and before and (before[-1] in {"be", "get", "being"} or "with" in words[max(0, n - 12):n] and before[-1] not in {"was", "were", "is", "are", "been", "the"}):
        return "behind", n - (before[-1] in {"be", "get", "being"}), n + size
    if w in _PARTED or later and w in ("take", "taking"):
        for k in range(n + 2, min(n + 14, len(words))):
            if words[k] in _STOP or words[k] in _ORDERS or words[k] in _PARTED:
                break
            if words[k] in _AWAY:
                return "between", n, k
    return _verb_behind(words, n, later)


def _verb_behind(words: Sequence[str], n: int, later: bool) -> tuple[str, int, int] | None:
    """The verbs of Hindi, which stand after the rows they speak of."""
    w, last = words[n], words[n - 1] if n else ""
    end = n + 1
    while end < len(words) and words[end] in _AUX and end < n + 4:
        end += 1
    told = w in _TAKEN_OFF or w in _LEFT and end > n + 1 or w in ("bahar", "बाहर") and words[n + 1:n + 2] and words[n + 1] in {"nikal", "nikaal", "nikalo", "karo", "kar", "rakho", "निकाल", "निकालो", "करो", "रखो"}
    if w in _FETCHED:
        whom, place = n and set(words[max(0, n - 6):n]) & {"ko", "को"}, last in ("se", "से") and n > 1 and words[n - 2] in _PLACE
        told = bool(place and (whom or later) or later and last in ("ko", "को"))
    if told:
        if last in ("mat", "मत", "na", "blank", "khali", "khaali", "empty", "खाली") or words[end:end + 1] and words[end] in ("mat", "मत", "nahi", "nahin", "नहीं", "blank", "khali", "khaali", "empty", "खाली"):
            return None                                    # "mat hatao"; "khali chhod do" leaves a column blank
        return "behind", n, end
    if w in _BESIDES:
        return "behind", n - (last in ("ke", "k", "के")), n + 1
    if w in _NO and words[n + 1:n + 2] and (words[n + 1] in _WANTED or words[n + 1] in _TAKEN_IN):
        return "behind", n, n + 2
    if w in _WANTED and words[n + 1:n + 2] and words[n + 1] in _NO or w in ("shamil", "शामिल") and words[n + 1:n + 2] and words[n + 1] in _NO:
        return "behind", n, n + 2
    return None


def phrases(text: str, later: bool = False) -> list[Phrase]:
    """Everything a message wants taken out. ``later``: it is about a finished table."""
    words = _words(text)
    bare = [w for w, _, _ in words]
    found: list[tuple[str, int, int]] = []
    n = 0
    while n < len(words):
        got = _verb(bare, n, later)
        if got:
            found.append(got)
        n = got[2] if got else n + 1
    out: list[Phrase] = []
    spared: list[int] = []                                 # the exceptions among them, by number
    for i, (side, first, end) in enumerate(found):
        low, high = found[i - 1][2] if i else 0, found[i + 1][1] if i + 1 < len(found) else len(words)
        behind = side == "behind"
        a, b = first, end
        if side == "between":
            a, b = first + 1, end
        elif not behind:
            b = end + (end < high and bare[end] in (":", "-", "–"))
            a = b
            while b < high and b < a + 40 and not (_ends(words, b) or b > a and (bare[b] in _ORDERS or bare[b] == "list" and (bare[b - 1] in _JOINS or bare[b + 1:b + 2] and bare[b + 1] in {"all", "every", "each", "me", "only", "out"}))):
                b += 1
            behind = a == b                                # "the cash ones, please remove"
        if behind and side != "between":
            a = b = first
            while a > low and a > first - 25 and not (_ends(words, a - 1) or bare[a - 1] in _ORDERS or bare[a - 1] in ("with", "do", "de") and side == "behind"):
                a -= 1
        while a < b and bare[a] in (",", ".", "-"):
            a += 1
        while a < b and bare[b - 1] in (",", ".", "-"):
            b -= 1
        exception = tuple(bare[first:end]) in _SPARES or bare[end - 1] in _BESIDES or bare[first] in _LEFT or bare[first] in _SPARED_BEHIND
        close = bool(out) and i > 0 and not any(_ends(words, k) or bare[k] in _ORDERS or bare[k] == "," for k in range(found[i - 1][2], first))
        if close and i - 1 in spared and not exception and side == "behind" and set(bare[found[i - 1][2]:first]) <= _ROWS | _ALL:      # "Kiran ke alawa sab hata do"
            last = out.pop()
            out.append(Phrase(" ".join(text[words[found[i - 1][1]][1] if not last.behind else last.at:words[end - 1][2]].split()), "", last.at, True, but=last))
            continue
        if close and exception and i - 1 not in spared and side == "after" and a < b:
            last, whole = out.pop(), text[words[a][1]:words[b - 1][2]]
            out.append(replace(last, words=" ".join(f"{last.words} {text[words[first][1]:words[b - 1][2]]}".split()), but=Phrase(whole, whole, words[a][1])))
            continue
        if exception:
            spared.append(i)
        if a >= b or all(w in _POINTERS for w in bare[a:b]) and side == "behind" and bare[first] in {"ke", "k", "के", *_BESIDES}:      # "iske alawa": besides this
            continue
        start, stop = words[a][1], words[b - 1][2]
        whole = text[min(start, words[first][1]):max(stop, words[end - 1][2] if side != "between" else words[min(end, len(words) - 1)][2])]
        out.append(Phrase(" ".join(whole.split()), text[start:stop], start, behind and side != "between", side == "without"))
    return out


_SPARES = _told("except, except for, excepting, excpet, exept, excep, other than, othr than, apart from, aside from, barring, all but, with the exception of, but not")
_SPARED_BEHIND = {"chhodkar", "chodkar", "chhodke", "chodke", "chhorkar", "chorkar", "chhodkr", "chodkr", "छोड़कर", "छोड़के", "छोडकर"}
_ALL = set("sab sabhi saare saari sabko baaki baki kuch all everything rest others ko the सब सभी सबको बाकी कुछ को".split())
_JOINS = {"and", ",", "aur", "और", "&"}
_POINTERS = {"is", "us", "iske", "uske", "inke", "unke", "isko", "usko", "in", "un", "ye", "yeh", "wo", "woh", "it", "this", "that", "इस", "उस", "इसके", "उसके", "इन", "उन", "ये", "वो", "aur", "और"}


def places(text: str, days: Sequence[tuple[int, int]]) -> dict[int, str]:
    """Which of the days in a text belong to something that is taken out: number of the day -> the words of the phrase."""
    from audit_agent.genesis import planner
    out: dict[int, str] = {}
    for p in phrases(text) if days else ():
        cuts = [m.span() for m in _CUT.finditer(p.text)]
        ends = [*zip([0, *(b for _, b in cuts)], [*(a for a, _ in cuts), len(p.text)])]
        for n, (a, b) in enumerate(reversed(ends) if p.behind else ends):
            mine = [k for k, (x, y) in enumerate(days) if x < p.at + b and p.at + a < y]
            rest = "".join(" " if any(x <= p.at + i < y for x, y in (days[k] for k in mine)) else p.text[i] for i in range(a, b))
            if n and (not mine or any(w not in planner._LITTLE and w not in _ROWS for w in wording.split(rest))):
                break                                      # "remove the March bills and list those of April"
            out.update({k: p.words for k in mine})
    return out


# ---------------------------------------------------------------------------------------------- what they speak of, as tests
_FLIP = {"<": ">=", ">=": "<", ">": "<=", "<=": ">", "=": "!=", "!=": "=", "in": "not in", "not in": "in", "blank": "filled", "filled": "blank"}


@dataclass(frozen=True)
class Test:
    """One test on one column. ``of``: figures, days, the values of a list, or the name of another column."""
    column: str
    sign: str
    of: tuple[Any, ...] = ()

    def _with(self, sign: str) -> str:
        if sign in ("blank", "filled"):
            return f"{self.column} is {'not ' * (sign == 'filled')}blank"
        if sign in ("in", "not in"):
            return f"{self.column} {'=' if sign == 'in' else '!='} {self.of[0]!r}" if len(self.of) == 1 else f"{self.column} {sign} ({', '.join(map(repr, self.of))})"
        return f"{self.column} {sign} {self.of[0]:.10g}" if isinstance(self.of[0], (int, float)) else f"{self.column} {sign} {self.of[0]}"

    def text(self) -> str:
        return self._with(self.sign)

    def opposite(self, f: Frame, grouped: bool = False) -> list[str]:
        """The ways not to meet it. A cell in which nothing stands does not meet a test on figures or days, so its row stays."""
        from audit_agent.genesis import blanks
        out = [self._with(_FLIP[self.sign])]
        if self.sign in ("<", "<=", ">", ">=") and not grouped:
            out += [f"{k} is blank" for k in f.kinds if (k == self.column or k in self.of or _names(self.column, k)) and blanks.gaps(f, k)]
        return out

    def said(self) -> str:
        """The same for the reply."""
        if self.sign in ("in", "not in"):
            return f"{self.column} is {'not ' * (self.sign == 'not in')}{' or '.join(map(str, self.of))}"
        if self.sign in ("blank", "filled"):
            return f"{self.column} is {'empty' if self.sign == 'blank' else 'filled in'}"
        words = {"<": "below", "<=": "at most", ">": "above", ">=": "at least", "=": "equal to", "!=": "not"}[self.sign]
        return f"{self.column} is {words} {self.of[0]:,.10g}" if isinstance(self.of[0], (int, float)) else f"{self.column} is {words} {self.of[0]}"


Line = list[Test]                                          # tests that all have to hold; several lines: any of them


@dataclass
class Reading:
    """What a phrase speaks of in one table."""
    lines: list[Line] = field(default_factory=list)
    days: bool = False                                     # some of it is about days alone, which when.py takes out
    cut: list[tuple[int, int]] = field(default_factory=list)     # days that stand for a part of a test, not for a limit of their own
    why: str = ""                                          # why it could not be read
    doubt: str = ""                                        # what the user should confirm
    asked: bool = False                                    # the model has read it


def _names(text: str, column: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(column)}(?!\w)", text, re.I))


_ROWS = set("""row rows entry entries line lines record records those ones one these them all bill bills invoice invoices voucher vouchers payment payments receipt receipts transaction transactions customer customers party parties vendor vendors supplier
 suppliers debtor debtors creditor creditors employee employees staff item items asset assets loan loans account accounts ledger ledgers order orders claim claims case cases anything everything any every each other others jo jin jinka jinki jinke jinhe wala wale wali waale vala vale un unko unhe unka in inko inhe
 dono sab saare saari sabhi log logon जो जिन जिनका जिनकी जिनके वाला वाले वाली उन उनको उन्हें इन इनको इन्हें सब सभी सारे बिल भुगतान लोग लोगों पार्टी खाते""".split())
_NOT_ROWS = set("""column columns col cols chart charts graph graphs sheet sheets tab tabs border borders gridline gridlines line lines colour colours color colors fill font bold formatting format heading headings header headers title titles footer note notes logo decimal decimals
 paise paisa formula formulas total totals subtotal subtotals grand signature watermark filter filters word words name names text sign symbol comma commas कॉलम रंग""".split())
_TAXES = set("gst cgst sgst igst vat cess tax taxes duty tds tcs freight discount rounding जीएसटी कर टैक्स".split())      # left out of an amount, not of a list
_TWICE = set("duplicate duplicates duplicated dupes repeated repeat repeats repetition double doubled twice dobara dubara dohra दोहरा दोहराए दोबारा डुप्लीकेट".split())
_LACKING = set("no not without missing blank empty lacking khali khaali nahi nahin nhi bina नहीं बिना खाली have has having given filled mentioned available there diya likha दिया लिखा".split())
_OWN = set("""total totals overall sum kul entry entries row rows record records ones one other others rest remaining balance amount value those already which whose where when having being completely fully only please from list table register under below above also both either
 wale wali wala waale waalon walon vala vale वाले वाली वाला वालों ko ke ki ka se me mein jo jin jinka jinki jinke unko unhe hai hain ho gaye gaya gayi chuke chuka chuki diye baaki baki s t too well dated date dates day month year tarikh tareekh din mahine से तक का के की को में है हैं गए गये गया गई चुके""".split())
_FROM_LIST = re.compile(r"\b(?:from|in|out of|of) (?:the |this |that |my |it'?s? )?(?:(?:final |whole |full |above |same )?(?:list|table|sheet|workbook|file|register|working|workpaper|paper|result|output|report|totals?|count|summary)|it|here)\b|\b(?:list|table|sheet|register|working|is|us) (?:me|mein|main) se\b|(?:सूची|लिस्ट|इस|शीट) (?:में )?से", re.I)
_CUT = re.compile(r",(?!\d)|/(?!\d)|\s+(?:and|aur|or|ya|nor|&|plus|as well as|evam|tatha|और|या|एवं|तथा|व)\s+", re.I)
_MONEY = r"(?:rs\.?|₹|inr|rupees)?\s*"
_FIGURE = r"(-?\d[\d,]*(?:\.\d+)?)(?:\s*(?:rs\b\.?|rupees|rupaye|rupaya|/-|₹|रुपये|रुपए|रु))?"
_MORE_WORDS, _LESS_WORDS = r"(?:zy?aa?da|jyada|jyaada|upar|uper|ooper|adhik|bad[aei]|ज़्यादा|ज्यादा|ऊपर|अधिक|बड़[ेीा])", r"(?:kam|neeche|niche|nichey|chh?ot[aei]|कम|नीचे|छोट[ेीा])"
_COMPARED: list[tuple[str, re.Pattern[str]]] = [(sign, re.compile(pattern, re.I)) for sign, pattern in (
    ("between", rf"\bbetween\s+{_MONEY}{_FIGURE}\s+(?:and|to|&)\s+{_MONEY}{_FIGURE}"), ("between", rf"{_FIGURE}\s+(?:se|से|to|aur|और)\s+{_FIGURE}\s+(?:tak|ke beech|ke bich|तक|के बीच)"),
    (">=", rf"(?:\bof\s+)?{_MONEY}{_FIGURE}\s*(?:(?:or|and|&)\s+(?:more|above|over|higher)\b(?!\s*(?:than\b|rs\b|₹|\d))|\+|(?:ya|aur|या|और)\s+(?:us ?se |is ?se |उससे )?{_MORE_WORDS})"),
    ("<=", rf"(?:\bof\s+)?{_MONEY}{_FIGURE}\s*(?:(?:or|and|&)\s+(?:less|below|under|lower)\b(?!\s*(?:than\b|rs\b|₹|\d))|(?:ya|aur|या|और)\s+(?:us ?se |is ?se |उससे )?{_LESS_WORDS}|(?:tak|तक)(?!\w))"),
    ("<=", rf"(?:\b(?:not|no) (?:more|higher|greater) than|\bnot (?:over|above|exceeding)|\bat (?:the )?most|\bup ?to|<=|≤)\s*{_MONEY}{_FIGURE}"), (">=", rf"(?:\b(?:not|no) (?:less|lower) than|\bnot (?:below|under)|\bat least|>=|≥)\s*{_MONEY}{_FIGURE}"),
    ("<", rf"(?:\b(?:less|lower|smaller|fewer) than|\bbelow|\bunder|<)\s*{_MONEY}{_FIGURE}"), (">", rf"(?:\b(?:more|greater|higher|larger|bigger) than|\bover|\babove|\bexceed(?:s|ing)?|\bbeyond|\bcrossing|>)\s*{_MONEY}{_FIGURE}"),
    (">", rf"{_FIGURE}\s*(?:se|से)\s+(?:bhi\s+)?{_MORE_WORDS}"), ("<", rf"{_FIGURE}\s*(?:se|से)\s+(?:bhi\s+)?{_LESS_WORDS}"), ("=", rf"(?:\bequal to|\bexactly|\bof|=)\s*{_MONEY}{_FIGURE}"),
    ("nil", r"(?<![\w.,])(?:zero|nil|0|shunya|jeero|शून्य|ज़ीरो|जीरो)(?![\w.,%])"), ("minus", r"\bnegative\b|\bminus\b"))]
_COUNTED = re.compile(r"\s*(?:%|per ?cent\b|days?\b|din\b|months?\b|mahin\w+|years?\b|saal\b|weeks?\b|hours?\b|दिन|महीन|साल|प्रतिशत)", re.I)


def _compared(text: str) -> tuple[list[tuple[str, float]], str, bool]:
    """(the comparisons with a figure in a text, the text without them, whether one counts days or a share and not money)."""
    out: list[tuple[str, float]] = []
    other = False
    for sign, pattern in _COMPARED:
        while m := pattern.search(text):
            numbers = [float(x.replace(",", "")) for x in m.groups() if x]
            other = other or bool(numbers) and bool(_COUNTED.match(text[m.end():]))
            out += [(">=", numbers[0]), ("<=", numbers[1])] if sign == "between" else [("=", 0.0)] if sign == "nil" else [("<", 0.0)] if sign == "minus" else [(sign, numbers[0])]
            text = f"{text[:m.start()]} \x00 {text[m.end():]}"
    return out, text, other


def _values(f: Frame) -> dict[str, dict[str, list[str]]]:
    """For every column of words: the words of a cell in small letters -> the cells written like that."""
    out: dict[str, dict[str, list[str]]] = {}
    for c, kind in f.kinds.items():
        if kind in ("text", "id") and c in f.df:
            held = out.setdefault(c, {})
            for v in f.df[c].dropna().unique():
                if key := " ".join(wording.split(str(v))):
                    held.setdefault(key, []).append(str(v))
    return dict(sorted(out.items(), key=lambda x: len(x[1])))


def _plain(word: str) -> set[str]:
    """A word, its stem and its English."""
    from audit_agent.genesis import checker
    from audit_agent.workpapers import corrections
    return {word, checker._stem(word), *(checker._stem(w) for w in corrections.in_english(word).split())}


def _heads(f: Frame) -> dict[str, set[str]]:
    from audit_agent.genesis import checker
    return {c: {checker._stem(w) for w in wording.split(c)} for c in f.kinds}


def _named(text: str, f: Frame, values: dict[str, dict[str, list[str]]]) -> list[tuple[int, int, str, list[str]]]:
    """The cells of the file a text names in full: (from, to, column, the cells)."""
    words = [(m.group().casefold(), m.start(), m.end()) for m in wording._WORD.finditer(text)]
    heads, spoken = _heads(f), {x for w, _, _ in words for x in _plain(w)}
    out: list[tuple[int, int, str, list[str]]] = []
    n = 0
    while n < len(words):
        for size in range(min(8, len(words) - n), 0, -1):
            said = " ".join(w for w, _, _ in words[n:n + size])
            forms = [said, said + "s", *([said[:-1]] if said.endswith("s") else []), *([said[:-2]] if said.endswith("es") else [])]
            hit = next(((c, held[k]) for c, held in values.items() for k in forms if k in held
                        and (len(said) > 2 and not says_no(held[k][0]) and said not in ("yes", "no", "not") and not said.isdigit() or heads[c] & (spoken - {said}))), None)
            if hit:
                out.append((words[n][1], words[n + size - 1][2], *hit))
                n += size
                break
        else:
            n += 1
    return out


def _part_named(words: Sequence[str], values: dict[str, dict[str, list[str]]]) -> tuple[str, list[str]]:
    """The cells that hold all these words among others: "Kiran" for "Kiran Traders"."""
    for c, held in values.items():
        every = {w for key in held for w in key.split()}
        meant = []
        for w in words:
            near = _plain(w) & every or set(get_close_matches(w, every, 1, 0.86) if len(w) >= 5 else [])
            near |= {x for x in every if len(w) >= 4 and x.rstrip("s") == w.rstrip("s")}
            if not near:
                break
            meant.append(near)
        else:
            found = [v for key, cells in held.items() if all(near & set(key.split()) for near in meant) for v in cells]
            if found and len(found) < max(2, len(held)):
                return c, found
    return "", []


def _figure_column(words: set[str], f: Frame, figure: float, only: Iterable[str]) -> str:
    """The column of figures a comparison is about: the one the words name, the one the plan put this figure on, or the only one there is."""
    figures = [c for c, kind in f.kinds.items() if kind == "number" and c in f.df]
    heads = _heads(f)
    weight = {c: len(heads[c] & words) for c in figures}
    best = [c for c in figures if weight[c] and weight[c] == max(weight.values())]
    if len(best) == 1:
        return best[0]
    held = [c for c in (best or figures) for text in only for part in re.split(r"\s+(?:and|or)\s+", text) if _names(part, c) and figure in {float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", part))}]
    if len(set(held)) == 1:
        return held[0]
    money = [c for c in figures if heads[c] & {"amount", "value", "balance", "total", "rupee"}]
    return figures[0] if len(figures) == 1 else money[0] if len(money) == 1 else ""


@dataclass
class _Item:
    tests: Line = field(default_factory=list)
    left: list[str] = field(default_factory=list)          # words nothing in the file explains
    noun: bool = False
    days: bool = False
    cut: list[tuple[int, int]] = field(default_factory=list)      # where days stand in it
    twice: bool = False
    rows: bool = False                                     # it speaks of rows, not of the look or of a column


def _item(text: str, at: int, f: Frame, values: dict[str, dict[str, list[str]]], ends: Any, only: Sequence[str]) -> _Item:
    """One part of the object: names, comparisons, days and what is left of it."""
    from audit_agent.genesis import checker, planner, rules, when
    out = _Item()
    names: dict[str, list[str]] = {}
    rest = text
    for a, b, column, cells in _named(text, f, values):
        names.setdefault(column, []).extend(cells)
        rest = rest[:a] + " " * (b - a) + rest[b:]
    out.tests = [Test(c, "in", tuple(dict.fromkeys(cells))) for c, cells in names.items()]
    spans = [s for s in when.read(rest, ends)]
    for s in reversed(spans):
        rest = rest[:s.at] + " " * (s.to - s.at) + rest[s.to:]
    figures, rest, other = _compared(rules._in_figures(rest))
    words = [w for w in wording.split(rest) if w not in planner._LITTLE or w in _LACKING or w in _ROWS]
    heads = _heads(f)
    spoken = {x for w in wording.split(text) for x in _plain(w)}
    out.rows = bool(set(words) & _ROWS) or any(w.endswith("s") and checker._stem(w) in heads[c] and w not in wording.split(c) for w in words for c, kind in f.kinds.items() if kind in ("text", "id"))      # "the donors"
    out.noun = bool(set(words) & (_ROWS - {"jo", "in", "un"}))
    if other:
        out.left.append("count")
    for sign, value in figures:
        column = _figure_column(spoken, f, value, only)
        if column:
            out.tests.append(Test(column, sign, (value,)))
        else:
            out.left.append(f"{value:g}")
    out.twice = bool(set(words) & _TWICE)
    nouns = {w for c, kind in f.kinds.items() if kind != "date" for w in heads[c]} | {checker._stem(w) for t in (f.source, *f.titles) for w in wording.split(t)} | {checker._stem(w) for w in _ROWS}
    lacks = set(words) & _LACKING
    about = [c for c in f.kinds if (heads[c] - {"no", "date", "number", "of"}) & spoken]
    open_ = [w for w in words if w not in _OWN and w not in lacks and not (w not in when._DEEDS and not w.endswith("ed") and _plain(w) & nouns)]
    if lacks and not out.tests and len(about) == 1 and not [w for w in open_ if not _plain(w) & heads[about[0]]]:       # "with no PAN", "jinka PAN nahi hai"
        out.tests, open_ = [Test(about[0], "blank")], []
    elif lacks - {"have", "has", "having", "there"}:
        open_ += sorted(lacks)
    if open_:
        column, cells = _part_named([w for w in open_ if w not in _LACKING], values) if not set(open_) & _LACKING else ("", [])
        if cells:
            out.tests, open_ = [*out.tests, Test(column, "in", tuple(cells))], []
    out.left += open_
    if spans:
        out.cut = [(at + s.at, at + s.to) for s in spans]
        if out.tests or out.left:
            for s in spans:
                column, _ = when.column_for(s, f, when._as_day(ends))
                tests = when._test(column, s, f, ends) if column else []
                if len(tests) != 1:
                    out.left.append(s.words)
                    continue
                out.tests += [_as_test(t, column) for t in tests[0]]
        else:
            out.days, out.cut = True, []
    return out


def _as_test(text: str, column: str) -> Test:
    """A test on days as when.py writes it: "Date >= 01-04-2026", "Month in ('Apr-2025')"."""
    rest = text[len(column):].strip()
    if rest.startswith("in "):
        return Test(column, "in", tuple(a or b for a, b in re.findall(r"'([^']*)'|\"([^\"]*)\"", rest)))
    sign, day = rest.split(" ", 1)
    return Test(column, sign, (day,))


def _split(text: str, f: Frame, values: dict[str, dict[str, list[str]]]) -> list[tuple[str, int, str]]:
    """The object part by part: (the words, where they stand in it, what joins them to the part before). A name such as "Kiran & Co" and the
    two ends of "between 5 and 10" stay together."""
    whole = [(a, b) for a, b, _, _ in _named(text, f, values)] + [m.span() for _, p in _COMPARED for m in p.finditer(text)]
    out, at, joined = [], 0, ""
    for m in _CUT.finditer(text):
        if any(a < m.end() and m.start() < b for a, b in whole):
            continue
        out.append((text[at:m.start()], at, joined))
        at, joined = m.end(), m.group().strip().casefold()
    return [x for x in [*out, (text[at:], at, joined)] if x[0].strip()]


def _apart(a: Test, b: Test) -> bool:
    """Whether no figure can meet both: "above 5000 and below 100"."""
    if a.sign[0] == b.sign[0] or "=" in (a.sign, b.sign):
        return a.sign[0] != b.sign[0] or a.sign == "=" == b.sign
    low, high = (a, b) if a.sign[0] == ">" else (b, a)
    return low.of[0] >= high.of[0]


def read(phrase: Phrase, f: Frame, ends: Any = None, only: Sequence[str] = (), ask: Callable[[str, Frame], list[Line]] | None = None) -> Reading | None:
    """What a phrase speaks of in one table; None when it speaks of no rows (a column, the look, a tax left out of a total)."""
    if phrase.but is None:
        return _read(phrase, f, ends, only, ask)
    spared = _read(phrase.but, f, ends, only, ask)         # "remove the cash bills other than those of Kiran"
    whole = _item(phrase.text, 0, f, _values(f), ends, only)
    every = not (whole.tests or whole.left or whole.days)  # "all the donors"
    gone = Reading([[]]) if every else _read(replace(phrase, but=None), f, ends, only, ask)
    if spared is None or gone is None:
        return None
    if spared.why or gone.why or spared.days or gone.days:
        return Reading(why="unread", cut=[*spared.cut, *gone.cut])
    lines = [[*line, *others] for line in gone.lines for others in product(*([Test(t.column, _FLIP[t.sign], t.of) for t in x] for x in spared.lines))]
    return Reading(lines, cut=[*spared.cut, *gone.cut], doubt=spared.doubt or gone.doubt, asked=spared.asked or gone.asked)


def _read(phrase: Phrase, f: Frame, ends: Any, only: Sequence[str], ask: Callable[[str, Frame], list[Line]] | None) -> Reading | None:
    values = _values(f)
    text = _FROM_LIST.sub(lambda m: " " * len(m.group()), phrase.text)
    parts = _split(text, f, values)
    if phrase.behind:                                      # the part beside the verb belongs to it whatever the others are
        parts = [(words, at, parts[n + 1][2] if n + 1 < len(parts) else "") for n, (words, at, _) in enumerate(parts)][::-1]
    out = Reading()
    first = min(parts, key=lambda x: x[1])[0] if parts else ""
    heads = _heads(f)
    for n, (words, at, joined) in enumerate(parts):
        one = _item(words, phrase.at + at, f, values, ends, only)
        figures = [t for t in one.tests if t.sign not in ("in", "blank")]
        if n == 0:
            if phrase.lacking and not (one.tests and all(t.sign == "in" for t in one.tests) and not one.left):
                return None
            if one.twice:
                return Reading(why="twice")
            if one.left or not one.tests and not one.days:
                told = set(wording.split(words))
                if not one.tests and (told & _NOT_ROWS or one.left and set(one.left) <= _TAXES or not one.left and not (one.rows or told & _ROWS)):
                    return None
                if told <= {"blank", "empty", "khali", "the", "all", "row", "rows", "line", "lines"} and told & {"blank", "empty", "khali"}:
                    return None                            # rows in which nothing stands are never taken in
                out.lines, out.cut = ask(text.strip(), f) if ask is not None else [], one.cut
                out.asked = True
                if not out.lines or not (one.rows or one.tests) and not _hindi(text) and not all(_speaks_of(text, line, f) for line in out.lines):
                    out.lines, out.why = [], "unread"      # "remove Sharma", and nothing in the file is called that
                return out
            out.lines, out.days, out.cut = [one.tests] if one.tests else [], one.days, one.cut
            continue
        if one.left or one.twice or not (one.tests or one.days):
            break
        if one.days:
            out.days = True
        elif figures and (joined == "," or not out.lines) and not one.noun:
            break
        elif out.lines and _both(one, words, joined, first, _merged(out.lines)[-1], heads, phrase.behind):
            out.lines = _merged(out.lines)
            out.lines[-1] = out.lines[-1] + one.tests
        else:
            out.lines.append(one.tests)
        out.cut += one.cut
    return replace(out, lines=_merged(out.lines))


_EITHER = {"or", "ya", "या", "nor", "/"}
_WHICH = {"that", "which", "who", "whose", "where", "jo", "jin", "jinka", "jinki", "jinke", "jinhe", "jinhone", "जो", "जिन", "जिनका", "जिनकी", "जिनके"}


def _both(one: _Item, words: str, joined: str, first: str, line: Line, heads: dict[str, set[str]], behind: bool) -> bool:
    """Whether the next part narrows the rows named before ("bills that are unpaid and above 5,000") or names more of them ("cash and those above 5,000")."""
    figure = next((t for t in one.tests if t.sign not in ("in", "blank")), None)
    if joined in _EITHER:
        return False
    if (last := next((t for t in line if figure and t.column == figure.column and t.sign not in ("in", "blank")), None)) is not None and figure is not None:
        return not _apart(last, figure)                    # "above 5,000 and below 9,000"
    if any(t.column == x.column for t in one.tests for x in line) or one.noun and not (behind and words == first):
        return False
    start = [w for w in wording.split(first) if w not in {"the", "all", "any", "every", "those", "these", "ones"}]
    if set(start) & _WHICH:
        return True
    noun = bool(start) and (start[0] in _ROWS or start != wording.split(first) and wording.split(first)[-1 - len(start)] in {"those", "these", "ones"})
    if behind and words == first:                          # "receipts in cash and below 5,000 should be excluded" is read from its end
        figure = next((t for t in line if t.sign not in ("in", "blank")), None)
    return noun and (figure is not None or any(_plain(w) & heads[t.column] for w in wording.split(words) for t in one.tests))


def _hindi(text: str) -> bool:
    return bool(re.search(r"[\u0900-\u097F]", text))


def _merged(lines: list[Line]) -> list[Line]:
    """Names of one column in one test."""
    out: list[Line] = []
    for line in lines:
        same = next((n for n, x in enumerate(out) if len(x) == len(line) == 1 and x[0].sign == line[0].sign == "in" and x[0].column == line[0].column), None)
        if same is None:
            out.append(line)
        else:
            out[same] = [Test(line[0].column, "in", tuple(dict.fromkeys([*out[same][0].of, *line[0].of])))]
    return out


# ---------------------------------------------------------------------------------------------- what only the model can read
_ASK = """Some words describe rows of a table. Write down the tests that exactly the described rows meet. Tests inside one line are joined by AND; for OR write one more line. Test only what the words speak of.
Days are plain numbers: 1 month = 30, 1 year = 365. Answer with JSON in one line."""


class Reader:
    """Puts a description of rows to the model, once for each: "the ones that are fully settled" -> Balance is at most 0."""

    def __init__(self, gateway: Any, ends: Any, engagement_id: str = "") -> None:
        self.gateway, self.ends, self.engagement_id = gateway, ends, engagement_id
        self.held: dict[tuple[str, str], list[Line]] = {}

    def __call__(self, words: str, f: Frame) -> list[Line]:
        key = (words, f.name)
        if key not in self.held:
            self.held[key] = self._ask(words, f)
        return self.held[key]

    def _ask(self, words: str, f: Frame) -> list[Line]:
        from audit_agent.genesis import rules
        from audit_agent.genesis.evidence import _show
        from audit_agent.genesis.gateway import Call, GatewayError, Outline
        subjects = rules._subjects(f, {}, self.ends)
        line = {"type": "object", "properties": {"when": {"type": "array", "items": rules._test_form(subjects, f), "minItems": 1, "maxItems": 3}}, "required": ["when"]}
        form = {"type": "object", "properties": {"lines": {"type": "array", "items": line, "minItems": 1, "maxItems": 3}}, "required": ["lines"]}
        days = "".join(f'\n  "{n}": number, worked out' for n in subjects if n.startswith("days from "))
        ask = rules.described([f]) + days + (f"\nThe period ends on {self.ends:%Y-%m-%d}." if self.ends else "") + f"\n\nThe rows described as: {words}\nWhich tests do these rows meet?"
        masked = Outline([{"headings": list(f.kinds), "rows": [[_show(r[c]) for c in f.kinds] for _, r in f.df.head(5).iterrows()]}])
        try:
            reply = self.gateway.ask(Call("conditions", [{"role": "system", "content": _ASK}, {"role": "user", "content": ask}], engagement_id=self.engagement_id, timeout=90, prefer_local=False, schema=form, outline=masked,
                                          request=words, instruction=_ASK, options={"temperature": 0, "num_predict": 400, "num_ctx": 8192}))
        except GatewayError:
            return []
        out = [[_from_model(t, f) for t in one.get("when") or []] for one in (reply.data or {}).get("lines") or []]
        return [[t for t in line if t is not None] for line in out] if out and all(line and None not in line for line in out) else []


def _from_model(test: dict[str, Any], f: Frame) -> Test | None:
    what, how, value = str(test.get("what")), test.get("is"), test.get("value")
    if m := re.fullmatch(r"days from (.+) to (.+)", what):
        what = f"{'period_end' if m.group(2) == 'the period end' else m.group(2)} - {'period_end' if m.group(1) == 'the period end' else m.group(1)}"
    elif what not in f.kinds:
        return None
    if how in ("is blank", "is filled"):
        return Test(what, "blank" if how == "is blank" else "filled") if what in f.kinds else None
    if sign := {"at most": "<=", "less than": "<", "at least": ">=", "more than": ">"}.get(str(how)):
        if isinstance(value, str) and value in f.kinds and value != what:
            return Test(what, sign, (value,))
        try:
            return Test(what, sign, (float(str(value).replace(",", "")),))
        except ValueError:
            return None
    held = {str(v).strip().casefold(): str(v) for v in f.df[what].dropna().unique()} if what in f.df else {}
    values = [held[k] for v in (value if isinstance(value, list) else [value]) for k in ([str(v).strip().casefold()] if str(v).strip().casefold() in held else get_close_matches(str(v).strip().casefold(), held, 1, 0.85))]
    return Test(what, "in" if how == "is one of" else "not in", tuple(dict.fromkeys(values))) if values else None


def _speaks_of(words: str, line: Line, f: Frame) -> bool:
    """Whether the words name what the model took them for: a word of the column or of the cell stands among them."""
    from audit_agent.genesis import checker
    said = {x for w in wording.split(words) if w not in _OWN and w not in _ROWS for x in _plain(w)}
    return all(any(checker._held(w, {checker._stem(x) for x in wording.split(f"{t.column} {' '.join(map(str, t.of))}")}) for w in said) for t in line)


# ---------------------------------------------------------------------------------------------- into the plan
def _stored(lines: list[Line]) -> list[list[list[Any]]]:
    return [[[t.column, t.sign, list(t.of)] for t in line] for line in lines]


def _lines(entry: dict[str, Any], f: Frame) -> list[Line]:
    return [[Test(c, sign, tuple(of)) for c, sign, of in line] for line in entry.get("tables", {}).get(f.name, [])]


def take(plan: Any, message: str, frames: Sequence[Frame], ends: Any, ask: Callable[[str, Frame], list[Line]] | None = None, later: bool = False) -> bool:
    """Reads what a message wants taken out and keeps it with the plan; whether there is anything of the kind."""
    from audit_agent.genesis import rules, when
    text = when.plain(message)
    used = [f for f in frames if any(f.name in s.tables for s in plan.sheets)]
    if not used:
        return False
    found, cut = False, []
    for p in phrases(text, later):
        only = [s.only for s in plan.sheets if s.only]
        got = {f.name: r for f in used if (r := read(p, f, ends, only, ask)) is not None}
        good = {k: r for k, r in got.items() if not r.why}
        if not got or not any(r.lines or r.why for r in got.values()):
            continue                                       # no rows are meant, or days alone, which when.py takes out
        found = True
        entry: dict[str, Any] = {"tables": {k: _stored(r.lines) for k, r in good.items() if r.lines}, "text": p.text}
        if not good:
            why = next(iter(got.values())).why
            entry["why"] = why
            if why == "twice":
                for s in plan.sheets:
                    f = next((f for f in used if f.name in s.tables), None)
                    if s.only and f is not None and rules.REPEATS.search(s.only):
                        entry["count"], s.only = len(rules.rows_met(s.only, f, ends, message) or []), ""
        cut += [c for r in got.values() if r.why for c in r.cut]
        for k, r in good.items():
            f = next(f for f in used if f.name == k)
            if r.doubt:
                entry["doubt"] = r.doubt
            if r.asked and r.lines and not all(_speaks_of(p.text, line, f) for line in r.lines):
                entry["doubt"] = f"I took these to be the rows where {_told_as(r.lines)}"
            cut += r.cut
        plan.removed[p.words] = entry
    if cut and plan.days:                                  # "cash payments of March": March is a part of that test, no limit on the rows by itself
        for a, b in cut:
            text = text[:a] + " " * (b - a) + text[b:]
        plan.days = [text if d == message else d for d in plan.days]
    return found


def _told_as(lines: list[Line]) -> str:
    return "; or ".join(" and ".join(t.said() for t in line) for line in lines)


def _group_level(sheet: Any, t: Test, f: Frame) -> str:
    """The column of the finished table a comparison is about, when every row of the table stands for several rows of the file."""
    from audit_agent.genesis import rules
    if t.sign in ("in", "not in", "blank", "filled") or not isinstance(t.of[0], (int, float)) or not rules.adds_up(sheet, f):
        return ""
    of_groups, _ = rules._of_the_groups(replace(sheet, only=t.text()), f)
    return next((c.name for c in sorted(sheet.columns, key=lambda c: -len(c.name)) if of_groups and _names(of_groups, c.name)), "")


def rows(lines: list[Line], f: Frame, ends: Any) -> set[int] | None:
    """The rows of the file that are to go; None when a test cannot be carried out."""
    from audit_agent.genesis import rules
    out: set[int] = set()
    for line in lines:
        met = [rules.rows_met(t.text(), f, ends, t.text()) for t in line]
        if any(m is None for m in met):
            return None
        out |= set.intersection(*(set(m or ()) for m in met))
    return out


def _about(part: str, lines: list[Line], gone: set[int] | None, f: Frame, ends: Any) -> bool:
    """Whether a part of a condition is the model's reading of the rows to be taken out, in the one direction or the other."""
    from audit_agent.genesis import rules
    if gone is not None and gone and (met := rules.rows_met(part, f, ends, part)) is not None and set(met) in (gone, set(range(len(f.df))) - gone):
        return True
    numbers = {float(x) for x in re.findall(r"-?\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", rules._in_figures(part)))}
    for t in (t for line in lines for t in line if _names(part, t.column)):
        if t.sign in ("in", "not in"):
            named = {str(v) for v in f.df[t.column].dropna().unique() if _names(part, str(v))} if t.column in f.df else set()
            if named and named <= set(map(str, t.of)):
                return True
        elif t.sign in ("blank", "filled"):
            if re.search(r"\b(?:blank|empty|missing|filled)\b", part, re.I):
                return True
        elif isinstance(t.of[0], (int, float)) and numbers and numbers <= {float(x.of[0]) for line in lines for x in line if x.column == t.column and x.of and isinstance(x.of[0], (int, float))}:
            return True
        elif isinstance(t.of[0], str) and _names(part, t.of[0]):
            return True
    return False


def _outside(request: str) -> str:
    """The message without what it wants taken out."""
    from audit_agent.genesis import when
    text = when.plain(request)
    for p in phrases(text, True):
        text = text[:p.at] + " " * len(p.text) + text[p.at + len(p.text):]
    return text


def _of_the_removed(sheet: Any, plan: Any, lines: list[Line], gone: set[int], f: Frame, ends: Any) -> bool:
    """One of several sheets that is meant to hold just the rows the others leave out: "one sheet for cash, another for everything except cash"."""
    from audit_agent.genesis import rules
    if len(plan.sheets) < 2 or not sheet.only or not gone or not set(rules.rows_met(sheet.only, f, ends, "") or range(len(f.df))) <= gone:
        return False
    said = _outside(plan.request)
    return any(_names(said, str(v)) if isinstance(v, str) else re.search(rf"(?<!\d){v:g}(?!\d)", said.replace(",", "")) for line in lines for t in line for v in t.of)


def into(sheet: Any, plan: Any, frames: Sequence[Frame], ends: Any) -> None:
    """The opposite of what is to be taken out as a condition of a sheet, in the place of what the model made of it."""
    from audit_agent.genesis import when
    f = next((f for f in frames if f.name in sheet.tables), None)
    if f is None:
        return
    for words, entry in plan.removed.items():
        lines = _lines(entry, f)
        gone = rows(lines, f, ends) if lines else None
        if not lines or gone is not None and _of_the_removed(sheet, plan, lines, gone, f, ends):
            continue
        ways = [[p for p in way if not _about(p, lines, gone, f, ends)] for way in when._parts(sheet.only)]
        ways = [[]] if any(not way for way in ways) else ways
        for line in lines:
            ways = [[*way, test] for way, test in product(ways, [x for t in line for x in t.opposite(f, bool(_group_level(sheet, t, f)))])]
        if len(ways) > 16:
            entry["why"] = "unread"
            continue
        sheet.only = " or ".join(dict.fromkeys(" and ".join(dict.fromkeys(way)) for way in ways))
        told = f"“{words}”: I took out {'the rows' if gone is None or any(_group_level(sheet, t, f) for line in lines for t in line) else f'{len(gone)} of the {len(f.df)} rows of {f.source}, those'} where {_told_as(lines)}."
        if gone == set():
            told = f"“{words}”: no row of {f.source} has {_told_as(lines)}, so there was nothing to take out."
        if told not in plan.remarks:
            plan.remarks.append(told)


def cells(plan: Any) -> set[str]:
    """The names of the file that stand in what is taken out: the user has spoken of them, if only by a part of the name."""
    return {str(v) for entry in plan.removed.values() for lines in entry.get("tables", {}).values() for line in lines for _, _, of in line for v in of}


def answered(plan: Any, wish: str) -> bool:
    """Whether some words of the request say nothing but what was taken out."""
    from audit_agent.genesis import planner
    mine = {w for words, entry in plan.removed.items() if entry.get("tables") for w in wording.split(words)}
    return bool(mine) and {w for w in wording.split(wish) if w not in planner._LITTLE} <= mine


_BACK = _told("only, just, sirf, keval, केवल, सिर्फ, instead, put back, add back, bring back, include again, add again, show again, back, wapas, vapas, phir se, dobara, वापस, फिर से, दोबारा, include, shamil, शामिल, bhi, भी, also")


def follow(before: dict[str, Any], message: str) -> tuple[dict[str, Any], list[str]]:
    """What stays taken out after a follow-up, and the conditions that go because the message wants the rows back ("add Kiran again")."""
    said = _outside(message)
    words = wording.split(said)
    if not any(_longest(words, n, _BACK) for n in range(len(words))):
        return dict(before), []
    stays, undone = {}, []
    for k, entry in before.items():
        tests = [Test(c, sign, tuple(of)) for lines in entry.get("tables", {}).values() for line in lines for c, sign, of in line]
        if tests and any(t.sign == "in" and any(_names(said, str(v)) or set(wording.split(str(v))) & set(words) - _ROWS - _OWN for v in t.of) for t in tests):
            undone += [t._with(_FLIP[t.sign]) for t in tests]
        else:
            stays[k] = entry
    return stays, undone


def put_back(sheet: Any, undone: Sequence[str]) -> None:
    from audit_agent.genesis import when
    if undone and sheet.only:
        ways = [[p for p in way if p not in undone] for way in when._parts(sheet.only)]
        sheet.only = "" if any(not way for way in ways) else " or ".join(dict.fromkeys(" and ".join(way) for way in ways))


# ---------------------------------------------------------------------------------------------- the finished table held against it
def kept(made: Any, plan: Any, ends: Any, frames: Sequence[Frame] = ()) -> list[str]:
    """Why a finished table is not Completed: rows stand in it that were to be taken out, others were lost with them, or nobody could tell which are meant."""
    sheet, table, out = made.sheet, made.table, []
    every = [*([made.main] if made.main is not None else []), *(f for f in [*made.frames, *frames] if f.name in sheet.tables)]
    for words, entry in plan.removed.items():
        if entry.get("why") == "twice":
            n = entry.get("count")
            out.append(f"“{words}”: {f'{n} rows of your file stand there more than once' if n else 'rows that stand there more than once'} are still in “{sheet.name}”. The file does not show which of them is the true one, so please tell me which to take out")
            continue
        if entry.get("why"):
            out.append(f"“{words}”: I could not tell which rows are meant, so they were not taken out of “{sheet.name}”")
            continue
        f = next((f for f in every if f.name in entry["tables"]), None)
        if f is None or table is None or not len(table):
            continue
        lines = _lines(entry, f)
        gone = rows(lines, f, ends)
        if gone is None:
            out.append(f"“{words}”: it could not be checked that no such row is left in “{sheet.name}”")
            continue
        if _of_the_removed(sheet, plan, lines, gone, f, ends):
            continue
        if entry.get("doubt"):
            out.append(f"“{words}”: {entry['doubt']}. Please confirm that these are the rows you mean")
        out += _left_in(made, words, lines, gone, f, ends, {x for e in plan.removed.values() for line in _lines(e, f) for t in line for x in t.opposite(f)})
    return list(dict.fromkeys(out))


def _left_in(made: Any, words: str, lines: list[Line], gone: set[int], f: Frame, ends: Any, others: set[str]) -> list[str]:
    """``others``: the conditions of all that was taken out. When a sheet has no further ones, every other row of the file has to stand in it."""
    from audit_agent.genesis import when
    sheet, table = made.sheet, made.table
    of_group = {t: c for line in lines for t in line if (c := _group_level(sheet, t, f)) and c in table}
    if of_group:                                           # "drop the parties below 10,000" in a list with a total for each party
        bad = 0
        for line in lines:
            entries = rows([[t for t in line if t not in of_group]], f, ends) if any(t not in of_group for t in line) else None
            for n in range(len(table)):
                figures = [table[c].iloc[n] for t, c in of_group.items() if t in line]
                holds = all(_is_figure(v) and _holds(float(v), t) for v, t in zip(figures, (t for t in of_group if t in line)))
                bad += bool(figures) and holds and (entries is None or bool(made.rows.of) and bool(set(made.rows.of[n]) & entries))
        return [f"“{words}” was not carried out in “{sheet.name}”: {bad} of its {len(table)} rows still have {_told_as(lines)}"] if bad else []
    if not made.rows.of or f is not made.main and made.main is not None and f.name != made.main.name:
        return _by_the_cells(made, words, lines, f)
    taken = {n for of in made.rows.of for n in of} | set(made.rows.taken)
    if wrong := sorted(taken & gone):
        at = ", ".join(str(int(f.df["_row"].iloc[n])) for n in wrong[:6]) if "_row" in f.df else ""
        return [f"“{words}” was not carried out in “{sheet.name}”: {len(wrong)} of its {len(taken)} rows are among those to be taken out, {_told_as(lines)}" + (f" (row {at}{' …' if len(wrong) > 6 else ''} of {f.source})" if at else "")]
    if not sheet.first and sheet.only and all(p in others for way in when._parts(sheet.only) for p in way) and (lost := set(range(len(f.df))) - gone - taken - _gone_otherwise(sheet, f, ends)):
        return [f"“{words}”: {len(lost)} rows of {f.source} that nobody asked to take out are not in “{sheet.name}” either"]
    return []


def _gone_otherwise(sheet: Any, f: Frame, ends: Any) -> set[int]:
    from audit_agent.genesis import rules
    met = rules.rows_met(sheet.only, f, ends, sheet.only)
    return set() if met is None else set(range(len(f.df))) - set(met)


def _is_figure(v: Any) -> bool:
    return isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) and v == v


def _holds(value: float, t: Test) -> bool:
    x = float(t.of[0])
    return {"<": value < x, "<=": value <= x, ">": value > x, ">=": value >= x, "=": round(value - x, 2) == 0, "!=": round(value - x, 2) != 0}[t.sign]


def _by_the_cells(made: Any, words: str, lines: list[Line], f: Frame) -> list[str]:
    """A table that does not say which rows of the file stand in it is judged by its own cells."""
    sheet, table = made.sheet, made.table
    for line in lines:
        shown = {t: next((c.name for c in sheet.columns if c.how == "copy" and c.source == t.column and c.name in table), "") for t in line}
        if not all(shown.values()) or any(t.sign not in ("in", *_FLIP) or t.of and isinstance(t.of[0], str) and t.sign not in ("in", "not in") for t in line):
            return [f"“{words}”: it could not be checked that no such row is left in “{sheet.name}”, because the table does not show which rows of your file stand in it"]
        bad = 0
        for n in range(len(table)):
            cells = [(table[shown[t]].iloc[n], t) for t in line]
            bad += all((str(v).strip().casefold() in {str(x).strip().casefold() for x in t.of}) == (t.sign == "in") if t.sign in ("in", "not in") else (v is None or v != v or v == "") == (t.sign == "blank") if t.sign in ("blank", "filled")
                       else _is_figure(v) and _holds(float(v), t) for v, t in cells)
        if bad:
            return [f"“{words}” was not carried out in “{sheet.name}”: {bad} of its {len(table)} rows still have {_told_as(lines)}"]
    return []


def outside(frames: Iterable[Frame], request: str, ends: Any) -> list[str]:
    """For work that looks at whole files: the rows a request wants left out although every row is looked at."""
    from audit_agent.genesis import when
    out = []
    held = [f for f in frames if not f.hidden]
    for p in phrases(when.plain(request)):
        for f in held:
            got = read(p, f, ends)
            if got is not None and got.lines and not got.why and (gone := rows(got.lines, f, ends)):
                out.append(f"“{p.words}” was not applied: this looks at every row of {f.source}, also the {len(gone)} where {_told_as(got.lines)}")
                break
    return list(dict.fromkeys(out))

