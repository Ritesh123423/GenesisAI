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
