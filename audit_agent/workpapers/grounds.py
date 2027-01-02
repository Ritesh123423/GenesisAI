"""Why a figure of the client was changed, and which evidence shows it (SA 230), taken from the user's own message.

A correction ends with the figure that is to stand. What the message says beyond that figure, and beyond its other wishes, is
the ground for it. Evidence is whatever somebody else could look up: a file of the engagement, or a document with its number
or its date. Both are told by where they stand and how they are written, not by a list of words; what is not given is asked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Iterable

from . import corrections
from .corrections import Figure, Known, Unclear

NO_REASON = "No reason given"

_STOP = re.compile(r"[;\n()–—]|\s-\s|[,:](?=\s|$)|\.(?=\s+[^\d\s]|\s*$)")
_JOIN = re.compile(rf"\s+(?P<join>{corrections.JOINS})\s+", re.I)
_CODE = re.compile(r"(?<![\w./-])[A-Za-z][A-Za-z0-9]*(?:[-/.][A-Za-z0-9]+)*(?![\w-])")
_NUMBER = re.compile(r"(?P<word>[^\W\d_]{2,})\.?\s+(?:(?:no|number)\.?\s*|#\s*)?(?P<number>\d{1,12})(?![\d,.]*\d|\s*%|\w)")
_PERIOD = re.compile(r"(?:fy|ay|q|h)\d", re.I)
_FIGURES_FROM = 1000        # a smaller number beside a word is a serial number or a page more often than an amount of the workbook


@dataclass
class Piece:
    text: str
    start: int
    end: int
    because: bool = False     # the user's own words say that a reason follows


@dataclass
class Grounds:
    why: str = ""
    proof: str = ""
    file: str = ""            # the file of this engagement the proof names


def _words(text: str) -> list[str]:
    """The words of a text that say something, in any script."""
    found = (w.strip("'’/.-") for w in re.findall(r"[^\W_][\w\u0900-\u097f'’/.-]*", corrections.plain(text)))
    return [w for w in found if w and w not in corrections._EMPTY and not re.fullmatch(rf"[\d.,]+|{corrections.JOINS}", w)]


def _slip(text: str) -> bool:
    """Whether a text names a slip ("typo", "a typing mistake"), and does not only say that the figure is wrong."""
    return any(m.group().startswith(("mis", "typo", "error")) for m in corrections._WRONG.finditer(corrections.plain(text)))


def _pieces(text: str, at: int = 0) -> list[Piece]:
    cuts = sorted([(m.start(), m.end(), "") for m in _STOP.finditer(text)] + [(m.start("join"), m.end("join"), m.group("join").casefold()) for m in _JOIN.finditer(f" {text}"[1:])])
    if first := re.match(rf"\s*(?P<join>{corrections.JOINS})\s+", text, re.I):
        cuts.insert(0, (first.start("join"), first.end("join"), first.group("join").casefold()))
    out: list[Piece] = []
    start, join, since = 0, "", 0
    for a, b, word in [*cuts, (len(text), len(text), "")]:
        if a < start:
            continue
        if text[start:a].strip():
            out.append(Piece(re.sub(r"^of\s+", "", text[start:a].strip(" ,.;:"), flags=re.I) if join else text[start:a].strip(" ,.;:"), at + (since if join else start), at + a, join not in ("", "as")))
            join = ""
        start, join, since = b, word or join, a if word else since
    return [p for p in out if p.text]


def _dates(text: str) -> set[Any]:
    from audit_agent.genesis import when
    return when.days(text)


def _reference(piece: Piece, known: Known, said: set[str]) -> tuple[bool, str, list[str]]:
    """(whether the piece names something that can be looked up, the file of the engagement it is, the words that name it). ``said``: the
    codes the correction itself names, which tell where the figure stands and prove nothing."""
    low = piece.text.casefold()
    for file in known.files:
        stem = [w for w in re.findall(r"[^\W_]+", file.rsplit(".", 1)[0].casefold()) if len(w) > 2 and not w.isdigit()]
        if file.casefold() in low or len(stem) > 1 and set(stem) <= set(re.findall(r"[^\W_]+", low)):
            return True, file, [file.casefold(), *stem]
    codes = [c for m in _CODE.finditer(piece.text) if re.search(r"\d", c := m.group()) and len(c) > 2 and not _PERIOD.match(c) and c.casefold() not in said
             and not piece.text[:m.start()].casefold().rstrip().endswith("cell")]
    numbers = [m.group("number") for m in _NUMBER.finditer(piece.text) if (m.group("word").casefold() not in corrections._EMPTY or m.group("word").casefold() in ("page", "no", "number"))
               and m.group("word").casefold() not in _MONTHS and not (float(m.group("number")) >= _FIGURES_FROM and float(m.group("number")) in known.figures) and m.group("number") not in said
               and not ((after := re.match(r"\s+([^\W\d_]{3,})", piece.text[m.end():])) and after.group(1).casefold() not in corrections._EMPTY | {"dated"})]
    days = _dates(piece.text) - known.days
    return bool(codes or numbers or days), "", [c.casefold() for c in codes]


_MONTHS = frozenset(w for m in "january february march april may june july august september october november december".split() for w in (m, m[:3]))


def _bare_mark(piece: Piece, codes: list[str]) -> bool:
    """A number or a date that only goes with the words before it: "bank letter, dated 4 April 2026"."""
    return not codes and not [w for w in _words(piece.text) if w not in _MONTHS and w not in ("dated", "dt")]


def told(pieces: Iterable[Piece], known: Known, said: Iterable[str] = (), asked: bool = False) -> Grounds:
    """The reason and the evidence some pieces of a message give. ``asked``: they answer the question for them, so any words are a reason."""
    out = Grounds()
    why: list[str] = []
    proof: list[str] = []
    codes = {s.casefold() for s in said}
    for piece in pieces:
        found, file, names = _reference(piece, known, codes)
        words = [w for w in _words(piece.text) if w not in names and w not in _MONTHS and w != "dated"]
        text = re.sub(r"^(?:as\s+)?per\s+", "", piece.text, flags=re.I)
        if found and why and not file and _bare_mark(piece, names) and not _slip(why[-1]) and not piece.because:
            proof.append(f"{why.pop()}, {text}")
        elif found:
            proof.append(text)
            out.file = out.file or file
            if piece.because or _slip(piece.text) or len([w for w in words if w not in known.words]) >= 3:
                why.append(text)
        elif piece.because and words or _slip(piece.text) or len([w for w in words if w not in known.words]) >= 2 or asked and _answers(piece.text, words):
            why.append(text)
    out.why, out.proof = "; ".join(why), "; ".join(proof)
    return out


def _answers(text: str, words: list[str]) -> bool:
    """Whether the answer to the question for the reason says anything beyond "yes"."""
    said = re.findall(r"[^\W\d_][^\W_]*", text)
    return bool(words or len(said) > 2) and corrections.chosen(said[0], ("yes", "no")) is None


def _wishes(text: str, known: Known, explained: bool = False) -> list[Any]:
    """The changes some words ask for. ``explained``: they stand where a reason is given, so "one bill was left out" tells what happened to
    the figure; a check is asked for there only when the words say check, or turn to the one who made the workpaper."""
    wishes = [w for w in corrections.read(text, known) if not isinstance(w, Unclear)]
    if explained and not corrections._CHECK_WORD.search(text.casefold()) and not re.search(r"\byou\b", text, re.I):
        wishes = [w for w in wishes if not isinstance(w, corrections.Check)]
    return wishes


def _new_figure(text: str, known: Known) -> float | None:
    return next((w.new for w in _wishes(text, known) if isinstance(w, Figure) and w.new is not None), None)


def _end_of_figure(text: str, known: Known) -> tuple[int, float] | None:
    """Where the first correction of a message is complete, and the figure it gives."""
    marks = sorted({(m.start("number") if "number" in m.re.groupindex else m.start(), m.end("scale") if "scale" in m.re.groupindex and m.group("scale") else m.end("number") if "number" in m.re.groupindex else m.end())
                    for pattern in (corrections._AMOUNT, corrections._PERCENT, corrections._NIL) for m in pattern.finditer(text)})
    for n, (_, end) in enumerate(marks):
        ends = [end, next((p.end for p in _pieces(text) if p.end >= end), len(text))]
        for stop in ends:
            if _new_figure(text[:stop], known) is None:
                continue
            while n + 1 < len(marks) and not _words(between := text[marks[n][1]:marks[n + 1][0]]) and not _STOP.search(between.replace(", not", "")) and not _JOIN.search(f" {between} "):
                n += 1                                   # "4,25,000 to 4,52,000", "4,52,000 not 4,25,000"
            stop = max(stop, marks[n][1])
            new = _new_figure(text[:stop], known)
            return (stop, new) if new is not None else None
    return None


def apart(message: str, known: Known, answer: bool = False) -> tuple[str, list[Piece]]:
    """A message that corrects a figure without the grounds it gives, and those grounds. Any other message comes back whole.
    ``answer``: it answers a question about the figure ("1,620, a typing mistake, register SR-3"), so its first part is the answer."""
    text = message.translate(corrections._DIGITS)
    found: tuple[int, float | None] | None = _end_of_figure(text, known)
    if found is None and answer and (parts := _pieces(text)):
        found = (parts[0].end, None)
    if found is None:
        return message, []
    end, new = found
    said = _codes(text[:end])
    shown = any(_reference(p, known, said)[0] for p in _pieces(text[end:], end))

    def ground(piece: Piece, tail: bool) -> bool:
        wishes = _wishes(piece.text, known, shown)
        if _slip(re.split(r"\s+", f"{piece.text} ")[0]):     # "typo in the register" tells what went wrong; "net pay is a typo" is another figure
            wishes = [w for w in wishes if not isinstance(w, Figure) or w.new is not None or w.row or w.cell or len(w.clues) > 1]
        if any(not isinstance(w, Figure) or w.new not in (None, new) and not (new is None and not w.clues) or w.new is None and not w.old for w in wishes) and not piece.because:
            return False
        words = [w for w in _words(piece.text) if w not in known.words]
        return piece.because or _slip(piece.text) or len(words) >= 2 or bool(words or tail and not wishes) and _reference(piece, known, said)[0]
    taken = [p for p in _pieces(text[end:], end) if ground(p, True)]
    for piece in _pieces(text[:end])[:-1]:
        rest = text[:piece.start] + " " + text[piece.end:end]
        if ground(piece, False) and _new_figure(rest.strip(" ,.;:"), known) == new:
            taken.insert(0, piece)
    if not taken:
        return message, []
    left, at = "", 0
    for piece in sorted(taken, key=lambda p: p.start):
        left, at = f"{left}{message[at:piece.start]} ", piece.end
    left = re.sub(rf"(?:\s*[,;:–—(.-]|\s+(?:{corrections.JOINS}))+\s*(?=[,;:)]|$)", "", " ".join(f"{left}{message[at:]}".split()), flags=re.I)
    return left.strip(" ,;:)"), sorted(taken, key=lambda p: p.start)


def _codes(text: str) -> set[str]:
    return {m.group().casefold() for m in _CODE.finditer(text) if re.search(r"\d", m.group())} | {n.replace(",", "") for n in re.findall(r"\d[\d,]*", text)}


def among(parts: list[str], given: Grounds, known: Known) -> tuple[Grounds, list[str]]:
    """The grounds among the parts of a message nobody had a use for, and the parts that are left."""
    found = {part: told(_pieces(part), known) for part in parts}
    used = {p: g for p, g in found.items() if g.why or g.proof}
    return Grounds("; ".join(x for x in (given.why, *(g.why for g in used.values())) if x), "; ".join(x for x in (given.proof, *(g.proof for g in used.values())) if x),
                   given.file or next((g.file for g in used.values() if g.file), "")), [p for p in parts if p not in used]


def _in_one_breath(message: str, known: Known) -> tuple[str, str, str]:
    """A document named together with the figure ("as per challan CH-88 the PF should be 1,620"): (the message without it, the document, its
    file). A file the workbook is not made from can only be meant so; where another one is named, it may be the place of the figure."""
    for file in known.others:
        if m := re.search(rf"(?:\b(?:as\s+)?per\s+(?:the\s+)?)?(?<!\w){re.escape(file)}", message, re.I):
            rest = f"{message[:m.start()]} {message[m.end():]}"
            if _new_figure(rest, known) is not None:
                return rest.strip(" ,"), file, file
    if m := re.match(r"\s*(?:as\s+)?per\s+", message, re.I):
        ends = [m.end() + w.end() for w in re.finditer(r"\S+", message[m.end():])][:8]
        for n, end in enumerate(ends):
            named = message[m.end():end].strip(" ,.;:")
            found, file, _ = _reference(Piece(named, 0, len(named)), known, set())
            if not found or corrections._PLACE.search(corrections.take(named, known.words).text):
                continue
            while n + 1 < len(ends) and ((more := message[end:ends[n + 1]].strip(" ,.").casefold()).isdigit() or more in _MONTHS):      # "4 April 2026"
                n, end = n + 1, ends[n + 1]
            rest = message[end:].strip(" ,")
            return (rest, message[m.end():end].strip(" ,.;:"), file) if _new_figure(rest, known) is not None else (message, "", "")
    return message, "", ""


def of(message: str, known: Known, answer: bool = False) -> tuple[str, Grounds]:
    """(the message as it is to be read, the grounds it gives for the figures it corrects)."""
    text, document, file = _in_one_breath(message, known)
    request, pieces = apart(text, known, answer)
    if pieces or document:
        given = told(pieces, known, _codes(request))
        return request, Grounds(given.why, "; ".join(x for x in (document, given.proof) if x), file or given.file)
    parts = _pieces(message)
    if len(parts) > 1 and all(p.because for p in parts[1:]) and any(isinstance(w, corrections.Undo) for w in corrections.read(parts[0].text, known)):
        return parts[0].text, Grounds(why="; ".join(p.text for p in parts[1:]))      # "undo that because the challan was for April"
    return message, Grounds(why="; ".join(p.text for p in parts if p.because))


def answered(held: Figure, message: str, known: Known) -> list[Any] | None:
    """The correction with what the answer says about its reason and its evidence; as it was when that is a bare "yes", so that it is asked
    again. Empty when it is dropped, None when this is no answer."""
    yes = corrections.chosen(message, ("yes", "no"))
    if corrections.let_go(message) or yes == 1:
        return []
    if yes == 0:
        return [held]
    _, pieces = apart(message, known)                    # the correction may be said again, with its grounds this time
    got = told(pieces or _pieces(message.translate(corrections._DIGITS)), known, _codes(held.words), asked=True)
    text = corrections.take(message, known.words).text
    if not got.proof and (message.strip().endswith("?") or corrections._QUESTION.search(text) or corrections._work(text) or corrections._NEW_WORK.search(text)):
        return None
    for wish in _wishes(message, known, True):
        if not isinstance(wish, Figure) or wish.new is not None and held.new is not None and abs(wish.new - held.new) > 0.005 and (wish.clues or wish.row or wish.cell or wish.sheets):
            return None                                  # another wish, or a correction of its own
    if not (got.why or got.proof):
        return None
    return [replace(held, why="; ".join(x for x in (held.why, got.why) if x), proof="; ".join(x for x in (held.proof, got.proof) if x), proof_file=held.proof_file or got.file)]


def handed_over(message: str, known: Known, files: Iterable[str]) -> bool:
    """Whether a message sent with files says no more than "here is the challan", in any language: two words that are not the file's name are
    too few to be sure that they give a reason, so it is asked for."""
    text = corrections.take(message, known.words).text
    named = {w for f in files for w in re.findall(r"[^\W\d_]+", f.casefold())}
    return len([w for w in _words(message) if w not in named]) <= 2 and not (any(p.because for p in _pieces(message)) or _slip(message) or _wishes(message, known) or corrections._work(text) or corrections._NEW_WORK.search(text) or corrections._QUESTION.search(text))


def question(why: str, proof: bool) -> str:
    """What is asked for when a figure of the client has no reason, or no evidence, yet."""
    if proof:
        return "What is the reason for the change?"
    if why:
        return f"Reason noted: “{why[:80]}”. Which document shows it? Give the file’s name, or the document with its number or date."
    return "What is the reason for the change, and which document shows it? Give the file’s name, or the document with its number or date."


def headed(texts: Iterable[str]) -> set[Any]:
    """The days the headings of a workbook name ("as at 31 March 2026"): they say what it is about and prove nothing."""
    return {d for t in texts if len(t) <= 120 and not t.startswith("=") and re.search(r"\d\s+[^\W\d_]{3,}|[^\W\d_]{3,}\s+\d", t) for d in _dates(t)}


def beside(proof: str, file: str, known: Known) -> bool:
    """Whether the evidence names anything else than this file."""
    left = re.sub(re.escape(file), " ", proof, flags=re.I)
    return left.casefold() != proof.casefold() and _reference(Piece(left, 0, len(left)), replace(known, files=[f for f in known.files if f != file]), set())[0]


def evidence(proof: str, file: str) -> str:
    """The evidence as the trail names it: whether the program holds it or only has the user's word for it."""
    if not proof:
        return ""
    return f"{proof}{'' if not file or file.casefold() in proof.casefold() else f' ({file})'} – {'a file of this engagement' if file else 'named by the user, not among the files here'}"
