"""Professional knowledge that does not depend on any model: methods shipped with GenesisAI, and what the user has approved.

``methods.json`` holds general methods. The versioned ``KnowledgeStore`` (agent/knowledge.py) holds what users add; only
APPROVED records are used, engagement-scoped ones only in their own engagement. A note may carry a jurisdiction, a
framework and the dates it is in force; notes that do not apply to the assignment are left out, not merely ranked lower.

``standards_catalogue.json`` holds the numbers and titles of standards and of the law, never their text; ``caro_2020.json`` says in
our own words what each clause of that Order asks for. ``references`` finds the ones that govern a subject; ``passages`` gathers
what an answer to a question without files may cite, and ``sourced`` writes under the answer which of it was really cited, takes
out a number whose note says nothing of the kind, and tells whether the content of a note stands behind the answer or only a title.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from audit_agent.agent.knowledge import STOPWORDS, telling
from audit_agent.agent.rag import bm25
from audit_agent.genesis.amounts import figures

CATALOGUE: dict[str, Any] = json.loads((Path(__file__).parent.parent / "standards_catalogue.json").read_text(encoding="utf-8"))
NO_SOURCE = "No source was found"
_WEB = re.compile(r"(?:https?://|www\.)\S+", re.I)
_OFFICIAL = re.compile(r"^(?:https?://)?(?:[\w-]+\.)*(?:gov\.in|nic\.in|gov\.np|icai\.org|ifrs\.org|rbi\.org\.in)(?:[/:]|$)", re.I)
_PROVISION = re.compile(r"\b(?:sections?|sec\.?|u/s|rules?|regulations?|articles?)\s*(?:no\.?\s*)?\d|\b(?:notifications?|circulars?)\s*(?:no\.?\s*)?[\w.\s/()-]{0,20}?\d", re.I)


@dataclass
class Note:
    title: str
    text: str
    authority: str = "method"          # method | standard | approved (added and approved by the user)
    source: str = ""
    topics: str = ""
    jurisdiction: str = ""
    framework: str = ""
    effective_from: str = ""
    effective_to: str = ""
    scope: str = "GENERAL"
    columns: list[str] = field(default_factory=list)   # of a usual layout: its columns, and which of them wait for evidence
    blank: list[str] = field(default_factory=list)
    rules: dict[str, str] = field(default_factory=dict)
    cautions: list[dict[str, str]] = field(default_factory=list)
    called: tuple[str, ...] = ()       # of a standard: its numbers, as ``named`` writes them

    @property
    def primary(self) -> bool:
        """Whether the source of the note is a standard or provision of the catalogue, or a provision on the site of a lawmaker. Only the source
        is read: what a note says of itself in its text proves nothing, and a page of somebody's on the web is somebody's word."""
        words = re.split(r"[\s|<>()\[\],;]+", self.source)
        said = " ".join(w for w in words if not (_WEB.match(w) and not _OFFICIAL.search(w)))
        held = {ref for ref in _catalogued() & set(named(said)) if not ref.startswith("section") or re.search(r"\bact\b", said, re.I)}      # "section 188 of our manual" is none
        return bool(held or _PROVISION.search(said) and any("." in w and _OFFICIAL.search(w) for w in words))

    def shown(self) -> str:
        return f"- {self.title}{f' ({self.source})' if self.source else ''}: {self.text}"


@lru_cache(maxsize=1)
def _shipped() -> tuple[Note, ...]:
    raw = json.loads((Path(__file__).parent / "methods.json").read_text(encoding="utf-8"))
    return tuple(Note(**n) for n in raw["notes"])


@lru_cache(maxsize=1)
def _layouts() -> tuple[Note, ...]:
    raw = json.loads((Path(__file__).parent / "layouts.json").read_text(encoding="utf-8"))
    return tuple(Note(**n) for n in raw["notes"])


def _approved(store: Any, engagement_id: str | None) -> list[Note]:
    if store is None:
        return []
    out = []
    for r in store.list(status="APPROVED", engagement_id=engagement_id or "", limit=500):
        p = r.get("provenance") or {}
        out.append(Note(r["title"], r["content"][:1200], "approved", str(p.get("source") or p.get("filename") or "approved by the user"),
                        r.get("category", ""), str(p.get("jurisdiction", "")), str(p.get("framework", "")),
                        str(p.get("effective_from", "")), str(p.get("effective_to", "")), r.get("scope", "GENERAL")))
    return out


def _stem(word: str) -> str:
    """ "inventories" and "inventory", "sampling" and "sample", "expenses" and "expense" come to the same."""
    if len(word) <= 4:
        return word[:-1] if len(word) == 4 and word.endswith("s") and not word.endswith("ss") else word
    return re.sub(r"(?:es|s|ing|ed|e)$", "", re.sub(r"ies$", "y", word))


def _words(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z]{3,}", text.casefold())]


def applies(note: Note, *, jurisdiction: str = "", framework: str = "", on: dt.date | None = None) -> bool:
    """A note tied to another country, framework or time does not apply. One without such a tie applies generally."""
    if note.jurisdiction and jurisdiction and note.jurisdiction.casefold() != jurisdiction.casefold():
        return False
    if note.framework and framework and note.framework.casefold() not in framework.casefold():
        return False
    day = on.isoformat() if on else ""
    return not (day and ((note.effective_from and day < note.effective_from) or (note.effective_to and day > note.effective_to)))


def search(query: str, *, store: Any = None, engagement_id: str | None = None, jurisdiction: str = "", framework: str = "",
           on: dt.date | None = None, limit: int = 3) -> list[Note]:
    """The notes that bear on a piece of work, best first (BM25 over title, topics and text; a user's approved note counts more)."""
    notes = [n for n in [*_shipped(), *_approved(store, engagement_id)]
             if applies(n, jurisdiction=jurisdiction, framework=framework, on=on)]
    return _best(query, notes, limit)


def layout(query: str, *, store: Any = None, engagement_id: str | None = None) -> Note | None:
    """How a working paper on this subject is usually laid out; None when no subject of the list is meant."""
    found = _best(query, list(_layouts()), 1)
    return found[0] if found else None


def _best(query: str, notes: list[Note], limit: int) -> list[Note]:
    """The notes that share the most telling words with the query (BM25 over title, topics and text)."""
    docs = [_words(f"{n.title} {n.title} {n.topics} {n.topics} {n.text}") for n in notes]
    if not docs:
        return []
    average = sum(map(len, docs)) / len(docs)
    seen: dict[str, int] = {}
    for d in docs:
        for w in set(d):
            seen[w] = seen.get(w, 0) + 1
    asked = set(_words(query))
    scored = []
    for n, d in zip(notes, docs):
        score = 0.0
        for w in asked & set(d):
            f = d.count(w)
            idf = math.log(1 + (len(docs) - seen[w] + 0.5) / (seen[w] + 0.5))
            score += idf * f * 2.2 / (f + 1.2 * (0.25 + 0.75 * len(d) / average))
        if score:
            scored.append((score * (1.5 if n.authority == "approved" else 1.0), n))
    scored.sort(key=lambda x: -x[0])
    best = scored[0][0] if scored else 0
    return [n for score, n in scored[:limit] if score >= 0.35 * best]


# ------------------------------------------------------------------------------------- standards by number and title
_ROMAN = {r: i for i, r in enumerate("i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx xxi".split(), 1)}
_NUMBER = r"\(?(?:\d{1,3}|[ivx]+)\)?(?![\w(])"
_RUN = rf"({_NUMBER}(?:\s*(?:,|&|/|and|or|aur|to)\s*{_NUMBER})*)"
_KINDS = (  # how a text names a standard: the kind, and what stands before its number
    ("sa", re.compile(r"\bsas?[\s-]*((?:\d{3})(?:\s*(?:,|&|/|and|or|aur)\s*\d{3})*)\b", re.I)),
    ("ind as", re.compile(rf"\bind[\s.-]*as[\s-]*{_RUN}", re.I)),
    ("ifrs", re.compile(rf"\bifrs[\s-]*{_RUN}", re.I)),
    ("ias", re.compile(rf"\bias[\s-]*{_RUN}", re.I)),
    ("nfrs", re.compile(rf"\bnfrs[\s-]*{_RUN}", re.I)),
    ("nas", re.compile(rf"\bnas[\s-]*{_RUN}", re.I)),
    ("as", re.compile(r"(?<!Ind )(?<!IND )(?<!ind )\bAS[\s-]*(\d{1,2})\b")),          # "as 5 of them" is no standard
    ("division", re.compile(rf"\bdivisions?\s*{_RUN}", re.I)),
    ("section", re.compile(r"(?:\bsections?|\bsec\.?|\bu/s|\bs\.)\s*((?:\d{3})(?:\s*(?:,|&|/|and|or|aur)\s*\d{3})*)(?![A-Z\d])", re.I)),
)
_CARO = re.compile(rf"(?:\bclauses?|\bcl\.?|\bcaro(?:\s*,?\s*2020)?|\b3)\s*{_RUN}", re.I)
_OTHER_LAW = re.compile(r"\b(?:income[\s-]*tax|i\.?t\.?\s*act|c?gst|tds|fema|sebi|contract\s+act)\b", re.I)


def _names(text: str) -> list[tuple[str, re.Match[str]]]:
    found = [(kind, m) for kind, pattern in _KINDS for m in pattern.finditer(text) if kind != "section" or not _OTHER_LAW.search(text)]
    if re.search(r"\bcaro\b", text, re.I):
        found += [("caro", m) for m in _CARO.finditer(text)]
    return sorted(found, key=lambda x: x[1].start())


def named(text: str) -> list[str]:
    """The standards and provisions a text names by number: "SA 570", "clause (vii) of CARO", "sections 186 and 188"."""
    out = []
    for kind, m in _names(text):
        for word in re.findall(r"\d+|\b[ivx]+\b", m.group(1).casefold()):
            number = int(word) if word.isdigit() else _ROMAN.get(word)
            if number:
                out.append(f"{kind} {number}")
    return list(dict.fromkeys(out))


@lru_cache(maxsize=1)
def _accounting() -> tuple[Note, ...]:
    out = []
    for t in CATALOGUE["topics"]:
        numbers = [(name, str(t[name])) for name in CATALOGUE["frameworks"] if t.get(name)]
        shown = ", ".join(n if name != "Indian GAAP (AS)" else f"{n} under Indian GAAP" for name, n in numbers)
        out.append(Note(f"{t['topic']}: {shown}", "", "standard", "accounting standards, number and title only", f"{t['topic']} {t['words'].replace('|', ' ')}",
                        called=tuple(named(", ".join(n for _, n in numbers)))))
    return tuple(out)


@lru_cache(maxsize=1)
def _catalogued() -> frozenset[str]:
    """Every standard and provision the catalogue holds, as ``named`` writes it."""
    return frozenset(ref for n in (*_audit(), *_accounting()) for ref in n.called)


@lru_cache(maxsize=1)
def _audit() -> tuple[Note, ...]:
    book, order = CATALOGUE["audit"], json.loads((Path(__file__).parent / "caro_2020.json").read_text(encoding="utf-8"))
    says = {f"caro {number}": text for number, text in order["clauses"].items()}
    return tuple(Note(f"{e['reference']}: {e['title']}", says.get(e["called"], ""), "method" if e["called"] in says else "standard",
                      f"{e['reference'].rpartition(', ')[2]} of CARO 2020, {order['source']}" if e["called"] in says else f"{book['issuers'][e['body']]}; number and title only", f"{e['body']} {e['title']} {e['words']}",
                      book["jurisdiction"], called=(e["called"],)) for e in book["entries"])


def references(area: str) -> list[Note]:
    """What an audit in India looks at for an area of the accounts: the auditing standard, the CARO clause and the section."""
    by_title = {n.title: n for n in _audit()}
    return [by_title[f"{e['reference']}: {e['title']}"] for e in CATALOGUE["audit"]["entries"] if e.get("areas") and re.search(e["areas"], area, re.I)]


# ------------------------------------------------------------------------------ sources for an answer without files
def _roots(text: str) -> list[str]:
    return [_stem(w) for w in re.findall(r"[a-z0-9]{2,}", text.casefold())]


def _about(question: str, notes: list[Note], limit: int) -> list[Note]:
    """The notes that are really about the question, best first. One word in common ("population", "capital") counts only when it is nearly
    the whole question; two or three words count sooner, and later in a long text than in a title. (Limits set on 18 audit questions and 18 about anything else.)"""
    asked = _roots(" ".join(telling(question)))
    docs = [_roots(f"{n.topics} {n.topics}" if n.called else f"{n.title} {n.title} {n.topics} {n.text}") for n in notes]      # what has a number is found by its subject
    scores = bm25(" ".join(asked), [" ".join(d) for d in docs])
    good = [(s, n) for s, n, d in zip(scores, notes, docs) if s >= {0: 1, 1: 0.35, 2: 0.22 if n.called else 0.3}.get(len(set(asked) & set(d)), 0.14 if n.called else 0.2)]
    good.sort(key=lambda x: -x[0])
    return [n for s, n in good[:limit] if s >= 0.55 * good[0][0]]


def passages(question: str, *, store: Any = None, engagement_id: str | None = None, limit: int = 4) -> list[Note]:
    """What the library holds on a question: standards by number and title, methods, and the notes the firm approved.
    (The playbooks of ``knowledge_base`` tell the program which of its tools to use. They support no answer to an auditor.)"""
    exact = [n for ref in named(question) for n in (*_audit(), *_accounting()) if ref in n.called]
    if exact:                                            # "CARO clause vii" says all; what else it asks may have a source of its own
        for _, m in reversed(_names(question)):
            question = question[:m.start()] + " " + question[m.end():]
        question = re.sub(r"\b(?:caro|2020|companies\s+act|2013|schedule\s+iii|paragraph|para|clauses?|sections?)\b", " ", question, flags=re.I)
    elsewhere = not exact and _OTHER_LAW.search(question) and re.search(r"\b(?:sections?|sec|u/s|rule)\b", question, re.I)     # a section of a law the catalogue does not hold
    rest = _about(question, [*(() if elsewhere else (*_audit(), *_accounting())), *_shipped(), *_approved(store, engagement_id)], limit)
    return list({n.title: n for n in [*exact, *rest]}.values())[:max(limit, len(exact[:8]))]


def instruction(found: list[Note]) -> str:
    """What the model is told about its sources. Notes of the firm are no words of the program: they go with the question."""
    own = "\n".join(f"[{i}] {n.title}" + (f" ({n.source})" if n.source else "") + (f": {n.text[:900]}" if n.text else "")
                    for i, n in enumerate(found, 1) if n.authority != "approved")
    if not found:
        return (f"SOURCES: the library holds nothing on this question. Say in one sentence: {NO_SOURCE}. Then answer from general "
                "knowledge only what you are sure of.")
    return ("SOURCES for this question, which comes without a file, so there is no evidence ID to cite. After each statement a source supports, "
            "put its number in square brackets, like [1]. A source given by number and title only tells which standard or provision governs the "
            f"matter: name it, and never quote it. Cite only what fits. If none fits, say in one sentence: {NO_SOURCE}.\n" + own).rstrip()


# The last thing the model reads before it answers. No figures: a line with two of them would be taken for a row of a file.
REMINDER = "Answer in at most two hundred words. Put the number of the source in square brackets after what it supports, like [1]."


def firm_notes(found: list[Note]) -> str:
    return "\n".join(f"[{i}] {n.title} (note approved by the firm): {n.text[:900]}" for i, n in enumerate(found, 1) if n.authority == "approved")


_CODE = re.compile(r"(```.*?(?:```|\Z)|`[^`\n]+`)", re.S)                      # in code a number in brackets is a place in a list
_NUMBERS = r"\d+(?:\s*(?:,|;|&|/|-|–|\band\b|\bor\b|\bto\b)\s*(?:sources?\s*)?\d+)*"
_BRACKET = rf"(?:\[(?!\d{{1,3}}(?:,\d{{3}})+\])\s*(?:sources?\s*:?\s*)?{_NUMBERS}\s*\]|\(\s*sources?\s*:?\s*{_NUMBERS}\s*\)|\[\s*sources?\s*\]|\[\])"
_BRACKETS = re.compile(rf"([ \t]*){_BRACKET}(?:\s*(?:,|;|&|\band\b)?\s*{_BRACKET})*", re.I)       # "[1][7]" and "[1], [7]" are one run
_CITED = r"\[\d+(?:, \d+)*\]"                            # how a run is written once it has been read
_ENDS = re.compile(rf"[.!?।][\"”’)*]*(?:\s*{_CITED})*(?=\s+[^a-z\s]|\s*$)")      # "ahead. [1] The next" belongs together, "ahead. [1] says" does not
_SHORTENED = frozenset("rs no nos sec secs cl para viz vs dr mr mrs ms co ltd pvt inr approx fig ref art reg a b c d e f g h i j k l m n o p q r s t u v w x y z".split())
_ITEM = re.compile(r"\s*(?:[-*•–]|\(?[\da-z]{1,4}[.)])\s")


def _terms(text: str) -> set[str]:
    """The words that say something, without the small ones: "dues" and "due" are one."""
    return {_stem(w) for w in re.findall(r"[^\W_]{2,}", re.sub(_CITED, " ", text).casefold()) if w not in STOPWORDS}


def _numbered(answer: str, last: int) -> str:
    """Every run of source numbers written in one way, "[1, 2]", with only the numbers that stand for a source; a run with none is taken out."""
    def run(m: re.Match[str]) -> str:
        numbers: list[int] = []
        for a, b in re.findall(r"(\d+)(?:\s*(?:-|–|\bto\b)\s*(?:sources?\s*)?(\d+))?", m.group(), re.I):
            numbers += range(max(int(a), 1), min(int(b), last) + 1) if b else [int(a)]
        kept = [str(n) for n in dict.fromkeys(numbers) if 1 <= n <= last]
        return f"{m.group(1)}[{', '.join(kept)}]" if kept else ""
    return "".join(part if i % 2 else _BRACKETS.sub(run, part) for i, part in enumerate(_CODE.split(answer))).strip()


def _statements(answer: str) -> list[tuple[int, int, str, str]]:
    """Where each statement starts and ends, its text (a line that ends with a colon says what its list says), and of an item the line above its list."""
    out: list[tuple[int, int, str, str]] = []
    at, lines, above = 0, answer.splitlines(keepends=True), ""
    for i, line in enumerate(lines):
        start = 0
        if line.strip() and not _ITEM.match(line):
            above = ""
        for m in [*_ENDS.finditer(line), None]:
            if m is not None and line[m.end():].strip() and (_ITEM.fullmatch(line[start:m.start() + 1] + " ")
                                                             or re.findall(r"[^\W\d_]+$|$", line[:m.start()])[0].casefold() in _SHORTENED):
                continue                                   # "1. The dues", "Rs. 5 crore", "S.O. 849"
            end = m.end() if m else len(line)
            if line[start:end].strip():
                out.append((at + start, at + end, line[start:end], above))
            start = end
        if out and re.sub(rf"{_CITED}|[*_\s]", "", line).endswith(":"):
            under, above = [], line
            for later in lines[i + 1:]:
                if later.strip() and not _ITEM.match(later):
                    break
                under.append(later)
            out[-1] = (*out[-1][:2], out[-1][2] + "".join(under), "")
        at += len(line)
    return out


_LAW_OF = re.compile(r"\b([a-z]+)\)?,?\s*\(?((?:19|20)\d\d)\b(?!-)", re.I)                # "Companies Act, 2013", "CARO 2020": the year is part of a name
_COUNTED_OFF = re.compile(r"\b(?:schedules?|chapters?|parts?)\s+([ivx]+)\b", re.I)       # "Schedule VII"
_PLACE = re.compile(r"\b([a-z]{3,})\.?\s+(\d+)\b(?![,.]\d)", re.I)                       # "paragraph 3"
_LETTER = r"\(([a-z]{1,2}|[ivx]+)\)"                                                  # "(h)" of section 43B(h)


def _figures(text: str) -> dict[tuple[str, float | str], str]:
    """Every figure of a text. What numbers a clause, a section or a schedule, in Roman letters or not, is a figure of its own kind, and so is "135(5)"."""
    out = figures(text)
    for _, m in [*_names(text), *(("", m) for m in (*_CARO.finditer(text), *_COUNTED_OFF.finditer(text)))]:
        for w in re.findall(r"\d+|\b[ivx]+\b", m.group(1).casefold()):
            if number := float(w) if w.isdigit() else float(_ROMAN.get(w, 0)):
                out[("clause", number)] = m.group().strip()
    return {**out, **{("code", f"{a}({b})".casefold()): f"{a}({b})" for a, b in re.findall(r"(\d+(?:-?[A-Z]{1,3})?)\s?\((\d{1,3})\)", text)}}


@lru_cache(maxsize=1)
def _laws() -> frozenset[tuple[str, str]]:
    """The laws the catalogue names, each as the last word of its name and its year: ("act", "2013")."""
    names = [*(e["reference"] for e in CATALOGUE["audit"]["entries"]), *CATALOGUE["audit"]["issuers"].values(), *(f["issuer"] for f in CATALOGUE["frameworks"].values())]
    return frozenset((a.casefold(), b) for name in names for a, b in _LAW_OF.findall(name))


def _not_given(text: str, above: str, note: Note) -> list[str]:
    """The figures of a statement that the text of its note does not give, as the statement writes them: numbers, amounts, percentages, periods, and the
    numbers of sections and clauses. What the note is called in its title and source ("CARO 2020, paragraph 3, clause (vii)") and the year of a law in its
    name are names. Of the line above a list all but a bare number counts: "the 3 points are:" counts the list."""
    called = [part.strip() for part in re.split(r",\s|[|;:]", f"{note.title} | {note.source}") if re.search(r"\d", part) and len(part.strip()) > 5]
    places = [(a.casefold(), b) for a, b in _PLACE.findall(f"{note.title} | {note.source}")]
    own = {*note.called, *named(f"{note.title} | {note.source}")}
    laws = _laws() | {(a.casefold(), b) for a, b in _LAW_OF.findall(f"{note.title} {note.source} {note.text}")}

    def bare(said: str) -> str:
        said = re.sub(r"(?<=[ivx])\(", " (", re.sub(rf"(?m)^{_ITEM.pattern}|{_CITED}", " ", said), flags=re.I)
        for part in called:                                # "MCA notification S.O. 849(E)"
            said = re.sub(rf"(?<!\w){re.escape(part)}(?!\w)", " ", said, flags=re.I)
        said = _PLACE.sub(lambda m: m.group(1) if any(n == m.group(2) and (a.startswith(w := m.group(1).casefold()) or w.startswith(a)) for a, n in places) else m.group(), said)      # "para 3"
        said = _LAW_OF.sub(lambda m: m.group(1) if (m.group(1).casefold(), m.group(2)) in laws else m.group(), said)
        for kind, m in sorted([*_names(said), *(("caro", m) for m in _CARO.finditer(said))], key=lambda x: -x[1].start()):
            numbers = [int(w) if w.isdigit() else _ROMAN.get(w, 0) for w in re.findall(r"\d+|\b[ivx]+\b", m.group(1).casefold())]
            if all(f"{kind} {n}" in own for n in numbers):
                said = f"{said[:m.start()]}{' ' * (m.end() - m.start())}{said[m.end():]}"
        return said
    says = bare(text)
    wanted = {**{k: v for k, v in _figures(bare(above)).items() if k[0] != "number"}, **_figures(says)}
    given = {*_figures(note.text), *(("letter", x) for x in re.findall(_LETTER, note.text))}
    given |= {("clause", n) for kind, n in given if kind == "number"}
    wanted.update({("letter", x): f"({x})" for x in re.findall(rf"(?<=[\dA-Z)]){_LETTER}", says)})
    return list(dict.fromkeys(words for figure, words in wanted.items() if figure not in given and not (figure[0] == "number" and ("clause", figure[1]) in wanted)))


def _says_so(text: str, above: str, terms: set[str], missing: list[str]) -> bool:
    """Whether a note stands behind a statement: every figure of the statement is in the note, and at least two of its words are. An item of one word
    ("- GST [1]") is read with the line above its list."""
    own = _terms(text)
    return not missing and (len(own & terms) >= 2 or len(own) == 1 and own <= terms and len(_terms(above) & terms | own) >= 2)


def _weighed(answer: str, found: list[Note]) -> tuple[str, set[int], set[int], dict[int, dict[int, list[str]]]]:
    """The answer with its numbers written in one way, the sources it merely cites, those whose content stands behind a statement, and by the
    place of a run the numbers that do not belong there, each with the figures its note does not give."""
    answer = _numbered(answer, len(found))
    marked, backing = set(), set()
    wrong: dict[int, dict[int, list[str]]] = {}
    has = {i: _terms(n.text) for i, n in enumerate(found, 1) if n.text.strip()}
    code = [m.span() for m in _CODE.finditer(answer)]
    for start, end, text, above in _statements(answer):
        marks = [m for m in re.finditer(_CITED, answer[start:end]) if not any(a <= start + m.start() < b for a, b in code)]
        listed = re.match(rf"(?:{_ITEM.pattern})?\s*{_CITED}", text)        # a line of the model's own list of sources says nothing
        only_title = {i for i in has if listed and _terms(text) <= _terms(f"{found[i - 1].title} {found[i - 1].source}")}
        for n, m in enumerate(marks):                       # "six months [1] and ten per cent [2]": each source answers for its own part
            part = text[marks[n - 1].end() if n else 0:m.start() if n + 1 < len(marks) else None]
            for i in map(int, re.findall(r"\d+", m.group())):
                if i not in has or i in only_title:
                    marked.add(i)
                elif _says_so(text, above, has[i], missing := _not_given(part, above, found[i - 1])):
                    backing.add(i)
                else:
                    wrong.setdefault(start + m.start(), {})[i] = missing
    return answer, marked, backing, wrong


def behind(answer: str, found: list[Note]) -> list[Note]:
    """The notes whose content stands behind a statement of the answer. Only one with a primary source makes the answer completed work."""
    return [found[i - 1] for i in sorted(_weighed(answer, found)[2])]


def refused(answer: str, found: list[Note]) -> list[Note]:
    """The notes a statement of the answer cites although they do not say it. One of them is enough to make the answer doubtful."""
    return [found[i - 1] for i in sorted({i for notes in _weighed(answer, found)[3].values() for i in notes})]


def sourced(answer: str, found: list[Note]) -> tuple[str, bool, bool]:
    """The answer with its sources written under it, whether it cites one of them, and whether the content of one stands behind it: a statement
    with its number that has at least two words in common with the note and no figure the note does not give. Neither the title of a standard nor its mere name does. Whatever the
    model claims, a number that stands for no source is taken out, so is one whose note says nothing of the kind, and a standard named from
    memory is shown with its real title."""
    answer, marked, backing, wrong = _weighed(answer, found)
    names = named(answer)

    def right(m: re.Match[str]) -> str:
        kept = [n for n in re.findall(r"\d+", m.group(2)) if int(n) not in wrong.get(m.start(2), ())]
        return f"{m.group(1)}[{', '.join(kept)}]" if kept else ""
    answer = re.sub(rf"([ \t]*)({_CITED})", lambda m: right(m) if m.start(2) in wrong else m.group(), answer)
    refused: dict[int, list[str]] = {}
    for notes in wrong.values():
        for i, missing in notes.items():
            refused[i] = list(dict.fromkeys([*refused.get(i, []), *missing]))
    cited = [i for i, n in enumerate(found, 1) if i in backing or i not in refused and (i in marked or set(n.called) & set(names))]
    line = {i: f"[{i}] {n.title}" + (f" ({n.source})" if n.source else "") for i, n in enumerate(found, 1)}
    known = {ref: n for n in (*_audit(), *_accounting()) for ref in n.called}
    covered = {ref for i in {*cited, *refused} for ref in found[i - 1].called}
    others = [known[ref].title for ref in names if ref in known and ref not in covered]
    in_a_note = {ref for n in found for ref in named(n.text)}                     # clause (xx) of CARO itself speaks of section 135
    unknown = [ref.upper() if " as" not in ref else "Ind AS" + ref[6:] for ref in names if ref not in known and ref not in in_a_note]
    out = answer.strip()
    if cited:
        out += "\n\n**Sources**\n" + "\n".join(f"- {line[i]}" for i in cited)
        if any(found[i - 1].authority == "standard" for i in cited):
            out += "\n\nThe library holds only the number and title of a standard. What is said about its content is the model's general knowledge, so read the standard itself."
        if bare := [found[i - 1].title for i in cited if i in backing and not found[i - 1].primary]:
            out += f"\n\nNo primary source (an Act, a standard, a rule or a notification) is named for {', '.join(f'“{t}”' for t in bare)}, so compare it with one before you rely on it."
    elif found:                                          # the library has something to say, even when the model does not
        if rest := [n for i, n in enumerate(found, 1) if i not in refused]:
            out += "\n\n**Sources the library holds on this subject** (the answer itself cites none of them)\n" + "\n".join(f"- {n.title}" + (f" ({n.source})" if n.source else "") for n in rest)
        out += "\n\nThe answer is the model's general knowledge, so check it against " + ("them" if rest else "the source") + " before you rely on it."
    else:
        out += ("" if NO_SOURCE.casefold() in answer.casefold() else f"\n\n**{NO_SOURCE}** in the program's library for this answer.") + \
            "\n\nThis is the model's general knowledge, so check it before you rely on it."
    if refused:
        out += "\n\n**Cited but not supported** (a statement cited this note, but the note says nothing of the kind, so its number was taken out there)\n" + \
            "\n".join(f"- {line[i].split('] ', 1)[1]}" + (f". Not in the note: {', '.join(f'“{w}”' for w in refused[i])}" if refused[i] else "") for i in sorted(refused))
    if others:
        out += "\n\nAlso named, with the real title so you can see whether it fits: " + "; ".join(dict.fromkeys(others)) + "."
    if unknown:
        out += f"\n\nNot in the program's list of standards, so check that it exists: {', '.join(unknown)}."
    return out, bool(cited), bool(backing)
