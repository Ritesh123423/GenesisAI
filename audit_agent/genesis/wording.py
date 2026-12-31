"""The words of a text in any script. Python's ``\\w`` leaves out the vowel signs of Hindi, so "महीने" would fall into "मह" and "न"."""
from __future__ import annotations

import re
import unicodedata

SIGNS = "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963"            # what stands on a letter and belongs to it
LETTER = rf"(?:[^\W\d_]|[{SIGNS}])"
_WORD = re.compile(rf"(?:[^\W_]|[{SIGNS}])+")


_QUOTED = re.compile(r"(?<!\w)(?:'[^'\n]*'|\"[^\"\n]*\")(?!\w)")
_AND, _OR, _AND_SIGN = re.compile(r"\s+and\s+"), re.compile(r"\s+or\s+"), re.compile(r"\s+(?:and|&)\s+")


def parts(condition: str, by: str = "and") -> list[str]:
    """The parts of a condition joined by "and" (also "&" when ``by`` is "&") or by "or". Inside quotation marks nothing is taken apart:
    'Kiran and Moti Stores' is one name."""
    masked = _QUOTED.sub(lambda m: "\x01" * len(m.group()), condition)
    out, at = [], 0
    for m in {"and": _AND, "&": _AND_SIGN, "or": _OR}[by].finditer(masked):
        out.append(condition[at:m.start()])
        at = m.end()
    return [*out, condition[at:]]


def quoted(text: str) -> list[str]:
    """The names of a list in quotation marks: "'Cash', 'NEFT'". Empty when anything else stands there: "'Cash' and Amount > 5000" is no list."""
    rest = _QUOTED.sub(" ", text).replace(",", " ")
    return [m.group()[1:-1] for m in _QUOTED.finditer(text)] if all(w in ("and", "or", "nor", "&") for w in rest.split()) else []


def split(text: str) -> list[str]:
    """The words and figures of a text in small letters."""
    return _WORD.findall(unicodedata.normalize("NFC", text).casefold())
