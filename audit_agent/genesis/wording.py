"""The words of a text in any script. Python's ``\\w`` leaves out the vowel signs of Hindi, so "महीने" would fall into "मह" and "न"."""
from __future__ import annotations

import re
import unicodedata

SIGNS = "\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963"            # what stands on a letter and belongs to it
LETTER = rf"(?:[^\W\d_]|[{SIGNS}])"
_WORD = re.compile(rf"(?:[^\W_]|[{SIGNS}])+")


def split(text: str) -> list[str]:
    """The words and figures of a text in small letters."""
    return _WORD.findall(unicodedata.normalize("NFC", text).casefold())
