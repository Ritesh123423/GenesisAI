"""Whether the entries a message speaks of are to be shown or to be taken out, read by the local model from the whole sentence.

There is no list of verbs here, in no language. The model writes down every description of entries the message holds ("the cash receipts",
"5000 se kam wale") and says of each whether these entries stand in the finished list. How sure it is of that word is taken from the chances
it gave the others: where it wavers, or calls the words unclear, the reading is ``open`` and the user is asked once. What was read is kept by
the text of the message, so that one message is read once, and with the plan, so that a later turn needs no second reading.
"""
from __future__ import annotations

import json
import math
import threading
from collections import OrderedDict
from collections.abc import Iterable, Sequence
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

IN, OUT, OPEN, ONLY = "in", "out", "open", "only"
SURE, LIKELY, HARDLY = 0.7, 0.6, 0.2                       # so sure the model has to be that entries go, or of any other word; below the last one they hardly go
CERTAIN, LOOKS = 0.9, 3                                    # below this the clause is read once more by itself, in so many clauses of a message
FIRM = 0.95                                                # below this "yes" is no firm one: an exception may hide in the words, or the verb behind the next description may be meant
MOST = 4000                                                # characters of a message that are read
_OF_A_LIST = "From the finished list: "
_LABELS = {"yes": IN, "no": OUT, "unclear": OPEN}

_SYSTEM = """Someone asks for a list or a table of entries, or for a change to one, in English, Hindi or a mix of both, in any spelling.
Write down every description of entries in the message, in the order they stand, and say for each whether these entries stand in the finished list.
"entries": the words of the message that describe them, copied exactly and in full, with every condition that belongs together, without the verb and without the word that makes an exception of them. "everything", "the rest", "sab", "baaki", "them", "unko" are a description too.
"in_list": "yes" when they are to be shown or kept, "no" when they are to be removed, excluded, skipped or are the exception, "unclear" when the words can mean both: to pick these entries out for the speaker, or to throw them out.
A column, the look of the table, or a tax inside an amount is no description of entries."""
_EXAMPLES: list[tuple[str, list[tuple[str, str]]]] = [
    ("list the library books, no dictionaries please", [("the library books", "yes"), ("dictionaries", "no")]),
    ("sirf Pune ki buses dikhao", [("Pune ki buses", "yes")]),
    ("only the torn ones", [("the torn ones", "yes")]),
    ("which buses have no permit?", [("buses have no permit", "yes")]),
    ("books not returned", [("books not returned", "yes")]),
    ("delhi wali bus hataa dena, aur 40 seat se choti bhi", [("delhi wali bus", "no"), ("40 seat se choti", "no")]),
    ("remove everything except the atlases", [("everything", "no"), ("the atlases", "yes")]),
    ("atlases ke alawa kuch nahi chahiye", [("atlases", "yes"), ("kuch", "no")]),
    ("phati hui books nikal do", [("phati hui books", "unclear")]),
    ("coins ki list do, purane wale nikal do", [("coins", "yes"), ("purane wale", "unclear")]),
    ("phati hui books hatao", [("phati hui books", "no")]),
    ("please drop all the old ones", [("all the old ones", "no")]),
    ("number of seats without the driver's seat, for each bus", [("each bus", "yes")]),
    ("phati hui books ko register se nikal do", [("phati hui books", "no")]),
    ("inhe nikaal do", [("inhe", "unclear")]),
    ("also show the buses to Pune", [("the buses to Pune", "yes")]),
    ("phati hui books ki list nikal do", [("phati hui books", "yes")]),
    ("जो किताबें फटी हैं और पुरानी हैं वो मत दिखाओ", [("जो किताबें फटी हैं और पुरानी हैं", "no")]),
    ("फटी किताबें निकाल दो", [("फटी किताबें", "unclear")]),
    ("Goa ke siva baaki trips dikhao", [("Goa", "no"), ("baaki trips", "yes")]),
    ("all trips apart from Goa", [("all trips", "yes"), ("Goa", "no")]),
    ("any but the red pens", [("any", "yes"), ("the red pens", "no")]),
    ("one page with the old coins and a second with all except the old coins", [("the old coins", "yes"), ("all", "yes"), ("the old coins", "no")]),
    ("look through those trips excluding the ones to Goa", [("those trips", "yes"), ("the ones to Goa", "no")]),
    ("seats per bus, day and night apart, excluding Pune", [("day and night apart", "yes"), ("Pune", "no")]),
    ("excluding Pune", [("Pune", "no")]),
    ("books with torn pages and under 100 pages should be left out", [("books with torn pages and under 100 pages", "no")]),
    ("except Goa and under 3 days", [("Goa", "no"), ("under 3 days", "no")]),
    ("delete the torn books other than those of Ravi", [("the torn books", "no"), ("those of Ravi", "yes")]),
    ("pull out the trips to Goa", [("the trips to Goa", "unclear")]),
    ("everything in the shop save the bread", [("everything in the shop", "yes"), ("the bread", "no")]),
    ("make the heading green and drop the column Seats", []),
]
_FORM = {"type": "object", "properties": {"said": {"type": "array", "maxItems": 12, "items": {"type": "object", "properties": {"entries": {"type": "string", "maxLength": 160}, "in_list": {"type": "string", "enum": list(_LABELS)}},
                                                                                          "required": ["entries", "in_list"]}}}, "required": ["said"]}


@dataclass(frozen=True)
class Said:
    """One description of entries in a message."""
    words: str
    at: int                                                # where it stands in the message
    stands: str                                            # in, out, open; only: the user was asked and wants nothing but these
    sure: float = 1.0
    gone: float = 0.0                                      # the chance that they are to go

    @property
    def to(self) -> int:
        return self.at + len(self.words)


_Key = tuple[str, str, bool]                               # the engagement, the message, whether it is about a finished list
_held: OrderedDict[_Key, tuple[Said, ...]] = OrderedDict()
_answered: ContextVar[dict[_Key, tuple[Said, ...]]] = ContextVar("answered", default={})     # what the user has settled in this turn  # noqa: B039  # never changed in place
_whose: ContextVar[str] = ContextVar("whose", default="")  # the engagement that is worked on: what was read for another one is not there
_KEPT = 400
_one_at_a_time = threading.RLock()


def remember(text: str, found: Iterable[Said], later: bool = False, engagement_id: str = "") -> tuple[Said, ...]:
    key = (engagement_id, text, later)
    with _one_at_a_time:
        _held[key] = tuple(found)
        _held.move_to_end(key)
        while len(_held) > _KEPT:
            _held.popitem(last=False)
        return _held[key]


def _known(text: str, later: bool | None) -> tuple[str, tuple[Said, ...]] | None:
    """The reading of this message, as it was read for the engagement that is worked on: what the user has settled first, then the last one."""
    with _one_at_a_time:
        held = list(reversed(_held.items()))
    return next(((its, found) for (whose, its, of_list), found in [*_answered.get().items(), *held]
                 if whose == _whose.get() and its.strip() == text.strip() and (later is None or of_list == later)), None)


def said(text: str, later: bool | None = None) -> tuple[Said, ...]:
    """What was read in this very message for the engagement that is worked on; nothing when no model has read it. A part of a message says nothing by
    itself: "cash" was read in many of them.
    ``later``: as a message about a finished list, as a new request, or whichever was read last."""
    known = _known(text, later) if text.strip() else None
    if known is None:
        return ()
    skip = len(text) - len(text.lstrip()) - (len(known[0]) - len(known[0].lstrip()))
    return tuple(replace(s, at=s.at + skip) for s in known[1])


def read_already(text: str, later: bool = False) -> bool:
    return _known(text, later) is not None


def settle(text: str, words: str, stands: str, later: bool = False) -> None:
    """The user has answered what was open. The answer holds for this turn only: the same message of somebody else is asked about again."""
    _answered.set({**_answered.get(), (_whose.get(), text, later): tuple(replace(s, stands=stands, sure=1.0) if s.words == words else s for s in said(text, later))})


def begin(engagement_id: str = "") -> None:
    """A turn of an engagement starts: no answer of an earlier one holds any more, and nothing that was read for another engagement."""
    _answered.set({})
    _whose.set(engagement_id)


def messages(text: str, later: bool = False) -> list[dict[str, str]]:
    shots = [m for q, a in _EXAMPLES for m in ({"role": "user", "content": q}, {"role": "assistant", "content": json.dumps({"said": [{"entries": e, "in_list": s} for e, s in a]}, ensure_ascii=False)})]
    return [{"role": "system", "content": _SYSTEM}, *shots, {"role": "user", "content": (_OF_A_LIST if later else "") + text}]


def hear(text: str, gateway: Any, engagement_id: str = "", later: bool = False) -> tuple[Said, ...] | None:
    """What a message says of its entries. None when no model can be asked. ``later``: it is about a finished list."""
    _whose.set(engagement_id)
    if read_already(text, later):
        with _one_at_a_time:
            if (engagement_id, text, later) in _held:
                _held.move_to_end((engagement_id, text, later))      # as a new request and as a follow-up: the one that is worked on counts
        return said(text, later)
    if not text.strip():
        return ()
    answer = _ask(text[:MOST], gateway, engagement_id, later)
    if answer is None:
        return None
    found, looks = taken(text[:MOST], *answer), 0 if answer[1] else LOOKS      # a second look needs to know how sure the first one was
    for one in [s for s in found if s.stands == IN and s.sure < FIRM and len(s.words.split()) > 2 and len(s.words) < len(text.strip())][:LOOKS - looks]:
        inside = _ask(one.words, gateway, engagement_id, False)      # "everything except cash" may have been copied as one description
        parts = taken(one.words, *inside) if inside else []
        if any(s.stands == OUT and s.gone >= CERTAIN for s in parts) and any(s.stands == IN for s in parts):
            n = found.index(one)
            found[n:n + 1] = [replace(s, at=s.at + one.at) for s in parts]
    for n, one in enumerate(found):
        start, end = _clause(text[:MOST], one)
        if not HARDLY <= one.gone < CERTAIN or end - start >= len(text.strip()) or looks >= LOOKS:
            continue
        looks += 1                                         # it wavers: the words around may have led it astray, so the clause is read without them
        again = _ask(text[start:end], gateway, engagement_id, later)
        alone = [s for s in taken(text[start:end], *again) if s.at + start < one.to and one.at < s.to + start] if again else []
        if len(alone) == 1:
            found[n] = replace(alone[0], at=alone[0].at + start)
    if later and any(s.stands == OUT for s in found):      # of a list that is there nearly every verb sounds like a removal: a word with two meanings keeps both
        bare = _ask(text[:MOST], gateway, engagement_id, False)
        both = [s for s in taken(text[:MOST], *bare) if s.stands == OPEN and s.sure >= LIKELY and s.gone < HARDLY] if bare else []
        found = [replace(s, stands=OPEN) if s.stands == OUT and any(o.at < s.to and s.at < o.to for o in both) else s for s in found]
    return remember(text, found, later, engagement_id)


def _clause(text: str, one: Said) -> tuple[int, int]:
    """The piece between two marks of punctuation in which a description stands."""
    marks = [n for n, c in enumerate(text) if c == "\n" or c in ",.;:!?।" and not text[n + 1:n + 2].strip()]     # not the comma of 5,000
    start = max((n + 1 for n in marks if n < one.at), default=0)
    end = min((n for n in marks if n >= one.to), default=len(text))
    start += len(text[start:end]) - len(text[start:end].lstrip())
    return start, start + len(text[start:end].rstrip())


def _ask(shown: str, gateway: Any, engagement_id: str, later: bool) -> tuple[dict[str, Any], list[dict[str, float]]] | None:
    """The answer of the model and how sure it was of each word; None when it gives none."""
    from audit_agent.genesis.gateway import Call, GatewayError
    try:
        reply = gateway.ask(Call("intent", messages(shown, later), engagement_id=engagement_id, timeout=90, schema=_FORM, request=shown, instruction=_SYSTEM,
                                 options={"temperature": 0, "num_predict": 600, "num_ctx": 8192, "chances": True}))
    except GatewayError:
        return None
    return None if reply.data is None else (reply.data, _certainty(getattr(reply, "chances", None) or [], len(reply.data.get("said") or [])))


def taken(text: str, data: dict[str, Any], sure: Sequence[dict[str, float]] = ()) -> list[Said]:
    """The answer of the model as places in the message. What does not stand there is passed over, unless it is to go: then it is open.
    ``sure``: how sure it was of each word. Without it (another provider, or no chances given) nobody knows how sure, so nothing goes on its word: that is open too."""
    out: list[Said] = []
    at = 0
    for n, one in enumerate(data.get("said") or []):
        label, words = str(one.get("in_list")), " ".join(str(one.get("entries") or "").split()).strip(" .,;:")
        start, end = _place(text, words, at)
        stands, known = _LABELS.get(label, OPEN), n < len(sure)
        how = sure[n] if known else {}
        go = how.get("no", 0.0) if known else float(stands != IN)      # that these go cannot be ruled out
        if not known:
            stands = IN if stands == IN else OPEN
        elif stands == OUT and go < SURE or stands == IN and go >= HARDLY:
            stands = OPEN
        elif stands == OPEN and how.get(label, 0.0) < LIKELY and go < HARDLY:
            stands = IN                                    # it wavers between shown and unclear
        if start < 0:
            if stands != IN and words:
                out.append(Said(words, 0, OPEN, 0.0, go))
            continue
        out.append(Said(text[start:end], start, stands, round(how.get(label, 0.0), 3), round(go, 3)))
        at = end
    return out


def _place(text: str, words: str, after: int) -> tuple[int, int]:
    """Where words stand in a text, or the longest piece of them that does: "bills for Pune" in "bills that are late and for Pune" is "for Pune".
    (-1, -1) when only a small part of them stands there."""
    pieces = words.split()
    for size in range(len(pieces), max(0, (len(pieces) - 1) // 2), -1):
        for n in range(len(pieces) - size, -1, -1):
            if (found := _standing(text, pieces[n:n + size], after, size == len(pieces)))[0] >= 0:
                return found
    return -1, -1


def _standing(text: str, pieces: list[str], after: int, anywhere: bool) -> tuple[int, int]:
    """Where these words stand one behind the other, whatever the case and the spaces between them."""
    low = text.casefold()
    if len(low) != len(text):
        low = text.lower() if len(text.lower()) == len(text) else text
    for start in (after, 0) if anywhere else (after,):
        at, first = start, -1
        for n, piece in enumerate(p.casefold() for p in pieces):
            found = low.find(piece, at)
            if found < 0 or n and low[at:found].strip():
                first = -1
                break
            first, at = found if n == 0 else first, found + len(piece)
        if first >= 0 and pieces:
            return first, at
    return -1, -1


def _certainty(chances: Sequence[dict[str, Any]], many: int) -> list[dict[str, float]]:
    """For every answer of the model the chances of the three words it could have said. ``chances``: its words one after the other, each with the
    logarithms of the chances of the words it thought of. Nothing when they are not as ``many`` as the answers: one chance too few or too many and
    each would be taken for the one beside it."""
    out, told = [], ""
    for one in chances:
        before, told = told, told + str(one.get("token") or "")
        word = str(one.get("token") or "").strip('" ')
        if word and any(k.startswith(word) for k in _LABELS) and before.rstrip('" ').endswith('"in_list":'):
            how = dict.fromkeys(_LABELS, 0.0)
            for other in one.get("top_logprobs") or []:
                said_ = str(other.get("token") or "").strip('" ')
                for k in _LABELS:
                    if said_ and k.startswith(said_):
                        how[k] += math.exp(float(other.get("logprob") or -99))
            out.append(how)
    return out if len(out) == many else []
