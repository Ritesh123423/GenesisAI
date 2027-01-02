"""Amounts as people say them, in figures: "20 lakh", "बीस लाख", "dhai crore", "twenty five thousand", "2,00,000"."""
from __future__ import annotations

import re
import unicodedata

_HINDI = """एक दो तीन चार पांच छह सात आठ नौ दस ग्यारह बारह तेरह चौदह पंद्रह सोलह सत्रह अठारह उन्नीस बीस इक्कीस बाईस तेईस चौबीस पच्चीस छब्बीस सत्ताईस अट्ठाईस उनतीस तीस
इकतीस बत्तीस तैंतीस चौंतीस पैंतीस छत्तीस सैंतीस अड़तीस उनतालीस चालीस इकतालीस बयालीस तैंतालीस चौवालीस पैंतालीस छियालीस सैंतालीस अड़तालीस उनचास पचास इक्यावन बावन तिरपन चौवन पचपन छप्पन सत्तावन अट्ठावन उनसठ साठ
इकसठ बासठ तिरसठ चौंसठ पैंसठ छियासठ सड़सठ अड़सठ उनहत्तर सत्तर इकहत्तर बहत्तर तिहत्तर चौहत्तर पचहत्तर छिहत्तर सतहत्तर अठहत्तर उनासी अस्सी इक्यासी बयासी तिरासी चौरासी पचासी छियासी सत्तासी अट्ठासी नवासी नब्बे
इक्यानवे बानवे तिरानवे चौरानवे पचानवे छियानवे सत्तानवे अट्ठानवे निन्यानवे सौ""".split()
_ROMAN = {1: "ek", 2: "do", 3: "teen tin", 4: "char chaar", 5: "paanch panch paach", 6: "chhe chhah che chhai", 7: "saat", 8: "aath", 9: "nau", 10: "das dus", 11: "gyarah gyara", 12: "barah baarah bara", 13: "terah", 14: "chaudah",
          15: "pandrah pandra", 16: "solah", 17: "satrah", 18: "atharah athara", 19: "unnis", 20: "bees bis", 25: "pachees pachis pacchis", 30: "tees tis", 35: "paintees paintis", 40: "chalis chaalis chalees", 45: "paintalis", 50: "pachas pachaas",
          60: "saath sath", 70: "sattar", 75: "pachattar pichhattar", 80: "assi", 90: "nabbe", 100: "sau", 0.5: "aadha adha आधा half", 1.5: "dedh dedhh derh डेढ़ डेढ", 2.5: "dhai dhaai adhai ढाई अढ़ाई", 1.25: "sava सवा"}
_ENGLISH = "one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()
_TENS = {30: "thirty", 40: "forty", 50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety"}
_SAID: dict[str, float] = {**{w: float(n) for n, w in enumerate(_HINDI, 1)}, **{w: float(n) for n, words in _ROMAN.items() for w in words.split()}, **{w: float(n) for n, w in enumerate(_ENGLISH, 1)},
                           **{w: float(n) for n, w in _TENS.items()}, **{f"{w} {u}": float(n + k) for n, w in {20: "twenty", **_TENS}.items() for k, u in enumerate(_ENGLISH[:9], 1)}, "पाँच": 5.0, "छः": 6.0, "छ:": 6.0, "पन्द्रह": 15.0, "a": 1.0, "half a": 0.5}
_UNITS: dict[str, float] = {w: value for value, words in {1e2: "hundred", 1e3: "thousand thousands hazar hazaar hajar hajaar हज़ार हजार k", 1e5: "lakh lakhs lac lacs laakh लाख", 1e6: "million millions mn",
                                                          1e7: "crore crores cr karod karor caror करोड़ करोड"}.items() for w in words.split()}


def _plain(text: str) -> str:
    """One way of writing for letters that have two ("ज़" as one sign or as two)."""
    return unicodedata.normalize("NFC", text)


_SAID, _UNITS = {_plain(k): v for k, v in _SAID.items()}, {_plain(k): v for k, v in _UNITS.items()}


def _any(words: object) -> str:
    return "|".join(re.escape(w).replace("\\ ", r"[\s-]+") for w in sorted(words, key=len, reverse=True))     # type: ignore[call-overload]


_AMOUNT = re.compile(_plain(rf"(?<![\w.])(?:(?P<half>saa?dhe|साढ़े|साढे)\s+)?(?:(?P<digits>\d[\d,]*(?:\.\d+)?)\s*|(?P<words>{_any(_SAID)})[\s-]+)(?P<unit>{_any(_UNITS)})(?![^\W\d_]|[\u0900-\u097f])"), re.I)


def said(text: str) -> dict[str, float]:
    """Every amount with a unit in the text: the words it is said in -> the figure."""
    out = {}
    for m in _AMOUNT.finditer(_plain(text)):
        number = float(m["digits"].replace(",", "")) if m["digits"] else _SAID[re.sub(r"[\s-]+", " ", m["words"].casefold())]
        out[m.group(0)] = round((number + (0.5 if m["half"] else 0.0)) * _UNITS[m["unit"].casefold()], 2)
    return out


def in_figures(text: str) -> str:
    """The text with these amounts written as figures ("over बीस लाख" -> "over 2000000")."""
    text = _plain(text)
    for words, value in sorted(said(text).items(), key=lambda x: -len(x[0])):
        text = text.replace(words, f"{value:.10g}")
    return text


# ------------------------------------------------------------------------------------------- every figure of a text
_PIECES = re.compile(r"\d{1,3}(?:,\d{2,3})*,\d{3}(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?|[\u0900-\u0965\u0970-\u097f]+|[^\W\d_]+|\S")
_PERIODS = ((re.compile(r"days?|din|दिन\w*", re.I), "days", 1), (re.compile(r"week(?:s|ly)?|haft[ae]|हफ़?्त\S*", re.I), "days", 7), (re.compile(r"month(?:s|ly)?|mahin\w+|maah|महीन\S*|माह", re.I), "months", 1),
            (re.compile(r"quarter(?:s|ly)?|timahi|तिमाही", re.I), "months", 3), (re.compile(r"year(?:s|ly)?|yrs?|saal|साल\S*|वर्ष\S*", re.I), "months", 12))
_PERCENT = re.compile(r"%|percent|pct|pratishat|प्रतिशत", re.I)
_COUNTING = frozenset([*_ENGLISH, *_TENS.values(), "hundred"])


def _number(pieces: list[str], i: int) -> tuple[float, int, bool] | None:
    """The number that starts at a piece, where it ends, and whether it is one by itself: "two" is, "do" and "one" are only before a unit."""
    total = part = 0.0
    at, sure = i, False
    while at < len(pieces):
        word = pieces[at].casefold()
        fits = part == 0 or part % 100 == 0
        if word[0].isdecimal() and not part:
            part, sure = float(word.replace(",", "")), True
        elif word in _SAID and (fits and _SAID[word] < 100 or part % 10 == 0 and part % 100 >= 20 and _SAID[word] < 10) and (at == i or word in _COUNTING):
            part, sure = part + _SAID[word], sure or word in _COUNTING and word != "one"
        elif word in _UNITS and (part or at > i and not total):
            if word == "hundred":
                part *= 100
            else:
                total, part = total + part * _UNITS[word], 0.0
            sure = True
        elif at > i and [p.casefold() for p in pieces[at:at + 3]] == ["and", "a", "half"]:
            part, at = part + 0.5, at + 2
        elif not (at > i and word in ("-", "and") and at + 1 < len(pieces) and pieces[at + 1].casefold() in _COUNTING and (part >= 20 if word == "-" else total or part >= 100)):
            break
        at += 1
    return (total + part, at, sure) if at > i else None


def figures(text: str) -> dict[tuple[str, float | str], str]:
    """Every figure of a text, whichever way it is written, and the words it stands in: "six months", "a 6-month" and "half a year" are one figure, so are
    "5 lakh" and "5,00,000", "ten per cent" and "10%". A number with letters of its own ("43B", "45-IA") is one of its kind. "One" by itself ("one of them") and "first" are no figures."""
    text = _plain(text)
    return {figure: text[start:end] for figure, start, end in places(text)}


def places(text: str) -> list[tuple[tuple[str, float | str], int, int]]:
    """The figures of ``figures``, each time one stands there, with where it starts and ends."""
    text = _plain(text)
    found = [(m.group(), m.start(), m.end()) for m in _PIECES.finditer(text)]
    pieces = [p for p, _, _ in found]
    out: list[tuple[tuple[str, float | str], int, int]] = []
    waiting: tuple[float, int, str] | None = None           # the "3" of "3 to 5 years"
    i = 0
    while i < len(pieces):
        read = _number(pieces, i)
        if read is None:
            i += 1
            continue
        value, at, sure = read
        start, ends = found[i][1], found[at - 1][2]
        close = re.match(r"-?([A-Z]{1,3})(?![^\W_])|([A-Za-z]{1,3})(?![^\W_])", text[ends:]) if pieces[at - 1][0].isdecimal() else None
        if close and not (close.group().casefold() in _UNITS or any(p.fullmatch(close.group().lstrip("-")) for p, _, _ in _PERIODS) or _PERCENT.fullmatch(close.group())):
            letters = (close[1] or close[2]).casefold()
            if letters in ("st", "nd", "rd", "th"):
                out.append((("number", value), start, ends + 2))
            else:
                out.append((("code", f"{value:.10g}{letters}"), start, ends + len(close.group())))
            i, waiting = at + (2 if close.group().startswith("-") else 1), None
            continue
        if pieces[at:at + 1] == ["("] and pieces[at + 2:at + 3] == [")"] and (again := _number(pieces, at + 1)) and again[0] == value:
            at += 3                                          # "six (6) months"
        while at < len(pieces) and pieces[at] in "-–'’":
            at += 1
        rest = pieces[at:at + 3]
        kind, size, used = "number", 1, 0
        if rest and _PERCENT.fullmatch(rest[0]) or [r.casefold() for r in rest[:2]] == ["per", "cent"]:
            kind, used = "percent", 1 if _PERCENT.fullmatch(rest[0]) else 2
        else:
            for n, piece in enumerate(rest[:2]):           # "six months", "six calendar months", "half a year"
                unit = next(((k, s) for p, k, s in _PERIODS if p.fullmatch(piece)), None)
                if unit and piece.casefold().endswith("ly") and value == 1:
                    break                                    # "a monthly list"
                if unit and (n == 0 or value == 0.5 and rest[0].casefold() in ("a", "an") or sure | (value == 1) and rest[0].isalpha() and len(rest[0]) > 3 and rest[0].casefold() not in _SAID and (value == 1 or piece.casefold().endswith("s"))):
                    (kind, size), used = unit, n + 1
                    break
        last = found[at + used - 1][2] if used else ends
        if waiting and kind != "number" and re.fullmatch(r"\s*(?:-|–|/|to|or|and|se)\s*", text[waiting[1]:start], re.I):
            if out and out[-1][0] == ("number", waiting[0]):
                out.pop()
            out.append(((kind, round(waiting[0] * size, 6)), waiting[1] - len(waiting[2]), last))
        if kind != "number" or sure:
            out.append(((kind, round(value * size, 6)), start, last))
        waiting = (value, ends, text[start:ends]) if kind == "number" else None
        i = at + used if used else read[1]
    return out
