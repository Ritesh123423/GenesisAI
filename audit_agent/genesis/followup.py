"""What a follow-up asks to change in a workbook that is already made, in any wording.

The program reads plain corrections by itself (workpapers/corrections.py). What it cannot read for certain is put to the local
model together with the sheets, headings and first rows of the workbook. The model fills in a form: looks, single figures or texts,
names, and changes of what the tables hold. Every entry is then held against the message and the workbook: a figure that was not
typed by the user, a sheet or a column that is not there, or words nobody wrote are thrown out. Nothing is changed here.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from typing import Any


from audit_agent.genesis.evidence import _show, idkey
from audit_agent.genesis.gateway import Call, Gateway, Outline
from audit_agent.genesis.planner import DOES, PARTS, _LITTLE, _bare, _form, _look, _text, left_out
from audit_agent.workpapers import corrections, looks
from audit_agent.workpapers.corrections import Change, Figure, Look, Undo, Wording

HERE, NEW, QUESTION = "this workbook", "new work", "a question"
ROWS = 4                     # rows of a sheet the model sees
_SKIP = ("Revision log", "Checks")

SYSTEM = """A workbook was made for the user earlier in this chat. Read the user's new message, which may be in English, Hindi or Hinglish and badly spelt, and write down every wish in it. Do not calculate anything and do not answer the message.

about: "this workbook" when something in it is to be corrected, added, taken out, sorted, limited, renamed or shown in another way, also when the user complains that something was forgotten. "new work" when the user wants another piece of work: another subject, other files, another check, a new workpaper. "a question" when the user only wants something explained.
wishes: one entry for each thing the user wants, at least one. words = copied from the message. means = the wish in a few plain English words. kind = one of:
- "look": colour, bold, borders, font, number format, decimals, width. part and do = what is changed; value = the colour, font or size.
- "cell": the user gives the right figure or text for one place ("row 9 is wrong, should be 500", "Asha ka balance 700 hona chahiye"). row = the row number the user names, or 0. column = the heading it stands under, or empty when the user does not say. beside = the name in that row. should_be = the figure or text, copied from the message.
- "name": a heading, title or word is to be called something else. old = as it is in the workbook now; new = as the user wants it.
- "table": what the tables hold is to change: a column added (also one that was missed or forgotten), taken out or worked out in another way; rows left out or added; only some rows wanted; other limits, bands, dates or period; another order; one more sheet; a chart.
- "undo": the last change is to be taken back.
- "other": anything else."""

_EXAMPLE = (("Sheet \"Diesel by vehicle\"\n  columns: Vehicle | Diesel cost | Share of total % | Driver's signature\n  row 6: HR-55 | 41,200.00 | 38.10 | \n  row 7: HR-12 | 36,900.00 | 34.12 | \n  row 8: Total | 78,100.00 | | \n\n"
             "MESSAGE: heading neela karo, HR-12 ka 39,600 hoga, litre wala column chhoot gaya, 500 se kam wale hata do aur Diesel cost ko Fuel cost likho"),
            {"about": HERE, "wishes": [
                {"words": "heading neela karo", "means": "blue header", "kind": "look", "part": "header", "do": "fill", "value": "blue", "at": ""},
                {"words": "HR-12 ka 39,600 hoga", "means": "the figure of HR-12 should be 39,600", "kind": "cell", "row": 0, "column": "", "beside": "HR-12", "should_be": "39,600"},
                {"words": "litre wala column chhoot gaya", "means": "add the missed column with the litres", "kind": "table"},
                {"words": "500 se kam wale hata do", "means": "leave out the rows below 500", "kind": "table"},
                {"words": "Diesel cost ko Fuel cost likho", "means": "call Diesel cost Fuel cost", "kind": "name", "old": "Diesel cost", "new": "Fuel cost"}]})


@dataclass
class Said:
    about: str = HERE
    wishes: list[Any] = field(default_factory=list)      # Look, Figure, Wording, Undo, Change
    lost: list[str] = field(default_factory=list)        # words of the message nothing here speaks for


def seen(book: Any) -> tuple[str, dict[str, list[str]]]:
    """The workbook as the model is shown it, and the headings of every sheet."""
    parts, heads = [], {}
    for ws in book:
        if ws.title in _SKIP or ws.sheet_state != "visible":
            continue
        tables = looks.roles(ws)["tables"]
        if not tables:
            continue
        top, left, right, last = tables[0][0], tables[0][1], tables[0][2], tables[0][3]
        names = [str(ws.cell(top, c).value or "").strip() for c in range(left, right + 1)]
        heads[ws.title] = [n for n in names if n]
        lines = [f'Sheet "{ws.title}"', "  columns: " + " | ".join(names)]
        for r in [*range(top + 1, min(last, top + ROWS) + 1), *([last] if last > top + ROWS else [])]:
            lines.append(f"  row {r}: " + " | ".join("" if isinstance(v := ws.cell(r, c).value, str) and v.startswith("=") else _show(v)[:28] if v is not None else "" for c in range(left, right + 1)))
        parts.append("\n".join(lines))
        if len(parts) >= 8:
            break
    return "\n".join(parts), heads


def schema(heads: dict[str, list[str]]) -> dict[str, Any]:
    columns = list(dict.fromkeys(n for names in heads.values() for n in names))[:80]

    def one(kind: str, **more: dict[str, Any]) -> dict[str, Any]:
        return _form(words=_text(160), means=_text(110), kind={"type": "string", "enum": [kind]}, **more)
    kinds = [one("look", part={"type": "string", "enum": list(PARTS)}, do={"type": "string", "enum": list(DOES)}, value=_text(40), at=_text(60)),
             one("cell", row={"type": "integer", "minimum": 0, "maximum": 100000}, column={"type": "string", "enum": [*columns, ""]}, beside=_text(60), should_be=_text(80)),
             one("name", old=_text(80), new=_text(80)), one("table"), one("undo"), one("other")]
    return _form(about={"type": "string", "enum": [HERE, NEW, QUESTION]}, wishes={"type": "array", "items": {"anyOf": kinds}, "minItems": 1, "maxItems": 8})


def read(message: str, book: Any, *, gateway: Gateway | None = None, engagement_id: str = "") -> Said:
    """What the message wants of this workbook. GatewayError when no model can be asked."""
    gateway = gateway or Gateway()
    text, heads = seen(book)
    masked = Outline([{"headings": names, "rows": []} for names in heads.values()])
    turns = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": _EXAMPLE[0]}, {"role": "assistant", "content": _compact(_EXAMPLE[1])}, {"role": "user", "content": f"{text}\n\nMESSAGE: {message.strip()}"}]
    reply = gateway.ask(Call("reading", turns, engagement_id=engagement_id, schema=schema(heads), timeout=120, prefer_local=False, outline=masked, instruction=SYSTEM, request=message,
                             options={"temperature": 0, "num_predict": 700, "num_ctx": 8192}))
    return held(reply.data or {}, message, book, heads)


def _compact(data: Any) -> str:
    import json
    return json.dumps(data, separators=(",", ":"), ensure_ascii=False)


def _typed(words: str, message: set[str]) -> bool:
    """Whether these words were taken from the message."""
    said = _bare(words)
    return bool(said) and sum(w in message or bool(get_close_matches(w, message, 1, 0.85)) for w in said) >= 0.6 * len(said)


def _figure_in(text: str) -> tuple[float | None, corrections.Amount | None]:
    amounts = corrections.take(text).amounts
    return (amounts[0].value, amounts[0]) if len(amounts) == 1 else (None, None)


def held(data: dict[str, Any], message: str, book: Any, heads: dict[str, list[str]]) -> Said:
    """The answer of the model as far as the message and the workbook bear it out."""
    out = Said(str(data.get("about") or HERE))
    moved = _to_class(message, " ".join(str(w.get("means") or "") for w in data.get("wishes") or []), book) if len(data.get("wishes") or []) == 1 and data["wishes"][0].get("kind") in ("name", "table", "cell", "other") else None
    said = set(_bare(message))
    typed = {round(a.value, 2) for a in corrections.take(message).amounts}
    words = {idkey(n): n for names in heads.values() for n in names} | {idkey(s): s for s in book.sheetnames}
    spoken: list[str] = []
    for one in data.get("wishes") or []:
        kind = one.get("kind")
        wish: Any = None
        if not _typed(str(one.get("words") or ""), said):
            continue                                                   # nobody wrote that
        if kind == "look":
            wish = _look(one, message.strip())
            if wish is not None and len(heads) > 1:
                wish.sheets = corrections.sheets_named(corrections.plain(message), list(heads))
        elif kind == "cell":
            wish = _cell(one, message, said, typed, heads)
        elif kind == "name":
            old, new = str(one["old"]).strip(), str(one["new"]).strip()
            real = words.get(idkey(old)) or next((words[k] for k in get_close_matches(idkey(old), words, 1, 0.8)), "")
            if real and new and _typed(new, said) and idkey(new) != idkey(real):
                wish = Look("sheet", "rename", new, [real], words=message.strip()) if real in book.sheetnames else Wording(message.strip(), "text", new, real)
            elif moved is not None:                                    # "its class should be …": the old word is what the cell says now
                wish = moved
        elif kind == "undo":
            wish = Undo(message.strip())
        elif moved is not None:
            wish = moved
        elif kind == "table":
            wish = Change(message.strip(), str(one["means"]).strip() or str(one["words"]), str(one["words"]).strip())
        if wish is not None:
            out.wishes.append(wish)
            spoken.append(str(one["words"]))
    if any(isinstance(w, Undo) for w in out.wishes):
        out.wishes = [w for w in out.wishes if isinstance(w, Undo)][:1]
        return out
    quoted = [w for w in data.get("wishes") or [] if w.get("kind") in ("other", "table") and _typed(str(w.get("words") or ""), said)]
    if not out.wishes and out.about == HERE and quoted:                # something is to change, and the form had no place for it
        out.wishes = [Change(message.strip(), str(quoted[0].get("means") or "").strip() or message.strip(), message.strip())]
        return out
    out.lost = left_out(message, [], " ".join(spoken))
    return out


_MOVES = re.compile(r"\b(?:mov\w*|put|class\w*|reclass\w*|chang\w*|treat\w*|shift\w*|set|should|keep|show\w*|plac\w*)\b", re.I)


def _to_class(message: str, means: str, book: Any) -> Figure | None:
    """"Move X to Y", where Y is what a column of the table says for other rows and X names one row: that one cell gets another word."""
    if not _MOVES.search(f"{means} {message}"):
        return None
    said, found = set(_bare(message)), []
    for ws in book:
        if ws.title in _SKIP or ws.sheet_state != "visible" or not (tables := looks.roles(ws)["tables"]):
            continue
        top, left, right, last = tables[0][:4]
        rows = {r: {c: str(v) for c in range(left, right + 1) if isinstance(v := ws.cell(r, c).value, str) and not v.startswith("=")} for r in range(top + 1, last + 1)}
        for c in range(left, right + 1):
            held = {r: t[c] for r, t in rows.items() if c in t}
            classes = [v for v in dict.fromkeys(held.values()) if any(w.isalpha() and len(w) > 2 for w in _bare(v)) and set(_bare(v)) <= said]
            if not 1 < len(set(held.values())) <= 8 or len(classes) != 1:
                continue
            words = {r: {w for k, v in t.items() if k != c for w in _bare(v) if len(w) > 2 and w not in _LITTLE} for r, t in rows.items()}
            named = [r for r in held if any(sum(w in x for x in words.values()) == 1 for w in words[r] & said - set(_bare(classes[0])))]
            if len(named) == 1 and held[named[0]] != classes[0]:
                clues = [w for w in words[named[0]] & said if sum(w in x for x in words.values()) == 1]
                found.append(Figure(message.strip(), None, sheets=[ws.title], clues=clues, heading=str(ws.cell(top, c).value or "").strip(), text=classes[0]))
    return found[0] if len(found) == 1 else None


def _cell(one: dict[str, Any], message: str, said: set[str], typed: set[float], heads: dict[str, list[str]]) -> Figure | None:
    """A figure or a text for one place; None when the user did not give it."""
    put, column = str(one["should_be"]).strip(), str(one["column"])
    amounts = corrections.take(put).amounts
    value = amounts[0].value if len(amounts) == 1 and re.fullmatch(r"[^\w]*(?:rs\.?|inr|₹)?\s*[-(]?[\d,.\s]+\)?\s*(?:%|lakhs?|lacs?|crores?|cr|dr|k)?\.?(?:/-)?", put, re.I) else None
    if not put or (round(value, 2) not in typed if value is not None else not _typed(put, said)):
        return None
    row = int(one["row"] or 0)
    if not column:                                       # a word that stands in one heading only names that column ("ICICI ka confirmation")
        spoken = set(_bare(f"{message} {one['means']}")) - set(_bare(str(one["beside"])))
        every = list(dict.fromkeys(n for names in heads.values() for n in names))      # the same heading on two sheets is one name
        told = [n for n in every if any(len(w) > 3 and sum(w in _bare(x) for x in every) == 1 for w in spoken & set(_bare(n)))]
        column = told[0] if len(told) == 1 else ""
    wish = Figure(message.strip(), value, row=row if row and row != value and re.search(rf"(?<!\d){row}(?!\d)", message) else None, sheets=corrections.sheets_named(corrections.plain(message), list(heads)) if len(heads) > 1 else [],
                  clues=[w for w in _bare(str(one["beside"])) if len(w) > 1 or w.isdigit()], heading=column, text="" if value is not None else put)
    if value is not None:
        wish.scale, wish.signed, wish.percent = amounts[0].scale, amounts[0].signed, amounts[0].percent
    return wish if wish.row or wish.clues else None
