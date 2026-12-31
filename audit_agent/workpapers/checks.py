"""Checks that need no model: a request made only of pieces of work the audit team carries out itself is answered by the
procedures alone, in seconds, with every figure worked out from the client's own file.

When the request asks for anything else as well, ``perform`` returns None and the request goes to the working paper maker,
which gives the model only what the procedures do not cover.
"""

from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Callable, Sequence

from . import asked, documents
from .maker import Outcome, _add_procedures, _layout
from .procedures import Procedure, relevant
from .readers import Inputs

# Parts of the general review of any listing: enough for a question about them, not for a whole working paper on an area.
GENERAL = {"totals", "cut_off", "missing_numbers", "negative_balances"}
INVOICE = {"supplier", "document_number", "document_date", "document_total", "invoice_arithmetic"}
RATIOS = {f"ratio:{name}" for name in asked.RATIOS}
PIECES = GENERAL | INVOICE | RATIOS | {"contents", "tally", "wrong_side", "depreciation", "pf", "esi", "prof_tax", "tds", "net_pay", "paid_twice", "cash_limit",
                    "credit_available", "credit_blocked", "tax_rate"}
_PAPER = re.compile(r"\bwork(?:ing)?\s*-?\s*pap\w*\b|\bwp\b|\bschedule\b(?!\s*(?:ii|2))|\blead\s+sheet\b", re.I)


_OWN_RULE = re.compile(r"\d(?:\.\d+)?\s*(?:%|per\s*cent|percent|pct|pratishat|fees?di|प्रतिशत|फीसदी|परसेंट)\s+(?:of|on|ka|ke|ki|का|के|की)\b(?!\s*(?:total|materiality))|\d(?:\.\d+)?\s*(?:%|प्रतिशत|फीसदी)\s*(?:का|के|की)\s"
                       r"|\s(?:ka|ke|ki|का|के|की)\s+\d+(?:\.\d+)?\s*(?:%|per\s*cent|percent|pct|pratishat|प्रतिशत|फीसदी|परसेंट)", re.I)


_SHOULD_BE = re.compile(r"\b(?:should|must|ought|supposed|has to|have to|hon[ai]|hot[ai]|chah?iye|chaiye)\b|चाहिए|होना|होता|होनी", re.I)


_EVERYTHING = re.compile(r"\b(?:everything|full|fully|complete|entire|whole|thorough\w*|statutory|poor[aie]|pur[aie]|sab ?kuch|all (?:the )?(?:files|data|documents|records|areas|workpapers))\b|पूरा|पूरी|पूरे|सब कुछ|सबकुछ", re.I)


def own_rule(request: str) -> bool:
    """Whether the user says himself how a figure is worked out ("levy should be 7% of turnover"): that is what is tested then, not everything."""
    return bool(_OWN_RULE.search(request) and _SHOULD_BE.search(request) and not _EVERYTHING.search(request))


def complete(request: str, planned: list[Procedure], names: list[str] | tuple[str, ...] = ()) -> bool:
    """Whether these procedures are all the request asks for: every piece carried out, or found impossible with its reason."""
    if _OWN_RULE.search(request):                        # "PF should be 12% of basic": his rule decides, not the one of the ready-made check
        return False
    wanted = set(asked.keys(request))
    settled = {k for p in planned for k in (*p.covers, *p.unable)}
    if not wanted or not wanted <= settled or _PAPER.search(request) and wanted <= GENERAL:
        return False
    return not asked.unrecognised(request, " ".join([*names, *(p.about for p in planned)]))


_KINDS = {"payslip": "payroll", "gst_return": "GST return", "unknown": "", "unidentified": "", "tabular_data": "", "spreadsheet": ""}


def contents(read: list[dict[str, Any]], left_out: Sequence[dict[str, str]] = ()) -> Procedure:
    """What each file is: its kind as recognised, its sheets or pages, and the headings of its first table."""
    rows, lines, unread = [], [], []
    for one in read:
        payload = one.get("payload") or {}
        meta, tables = payload.get("metadata") or {}, payload.get("tables") or []
        kind = str(meta.get("document_type") or one.get("type") or "")
        kind = _KINDS.get(kind.casefold(), kind.replace("_", " "))
        if not tables and not payload.get("sections"):
            unread.append(one["name"])
            rows.append([one["name"], "could not be read", one.get("problem") or ""])
            lines.append(f"- **{one['name']}**: could not be read" + (f" ({one['problem'].rstrip('.')})" if one.get("problem") else "") + ".")
            continue
        parts = []
        sheets = [(str((t.get("source_location") or {}).get("sheet") or ""), len(t.get("rows") or [])) for t in tables]
        if any(name for name, _ in sheets):
            parts.append("; ".join(f"sheet “{name}”, {count} rows" for name, count in sheets[:8]) + (f"; and {len(sheets) - 8} more sheets" if len(sheets) > 8 else ""))
        elif meta.get("page_count") or meta.get("pages"):
            pages = meta.get("page_count") or meta.get("pages")
            parts.append(f"{pages} page{'s' if pages != 1 else ''}" if isinstance(pages, int) else "")
        elif tables:
            parts.append(f"{sheets[0][1]} rows")
        headings = [str(h) for h in (tables[0].get("headers") or []) if str(h or "").strip()] if tables else []
        if len(headings) > 1:
            parts.append("columns " + ", ".join(headings[:7]) + (" …" if len(headings) > 7 else ""))
        detail = "; ".join(x for x in parts if x)
        rows.append([one["name"], kind or "not recognised", detail])
        lines.append(f"- **{one['name']}**: " + (f"looks like {'an' if kind[0].casefold() in 'aeiou' else 'a'} {kind}" if kind else "its kind was not recognised") + (f" ({detail})" if detail else "") + ".")
    for x in left_out:
        rows.append([x["name"], "not used", x["reason"]])
        lines.append(f"- **{x['name']}**: not used, because {x['reason']}.")
    return Procedure("contents", "What the files are", "", ["File", "What it is", "Details"], rows, covers=() if unread else ("contents",),
                     unable={"contents": f"{', '.join(unread)} could not be read"} if unread else {}, answer="\n".join(lines), agent="Document reader")


def _on_documents(data: Inputs, wanted: list[str], papers: list[dict[str, Any]]) -> tuple[list[Procedure], set[str]]:
    """The checks for invoices and financial statements, on documents and on statements kept in a workbook."""
    found: list[Procedure] = []
    used: set[str] = set()
    doubtful: list[str] = []
    on_figures = [k for k in wanted if k == "totals" or k in RATIOS]
    on_invoice = [k for k in wanted if k in INVOICE]
    for paper in papers:
        payload = paper.get("payload") or {}
        if (on_invoice or "totals" in on_figures) and documents.is_invoice(payload):
            pieces = on_invoice + (["invoice_arithmetic"] if "totals" in on_figures and "invoice_arithmetic" not in on_invoice else [])
            made = documents.invoice_checks(paper["name"], payload, pieces)
            for p in made:  # "is the total right?" about one invoice is its arithmetic
                if "totals" in on_figures and "invoice_arithmetic" in p.covers:
                    p.covers += ("totals",)
                elif "totals" in on_figures and "invoice_arithmetic" in p.unable:
                    p.unable["totals"] = p.unable["invoice_arithmetic"]
            found += made
            used |= {paper["name"]} if made else set()
        elif on_figures:
            before = len(data.statements)
            doubtful += documents.add(data, paper["name"], payload)
            used |= {paper["name"]} if len(data.statements) > before else set()
    if on_figures and data.statements:
        found += documents.statement_checks(data, on_figures, doubtful)
    return found, used


def perform(request: str, files: list[tuple[Path, str]], log: Callable[[str], None] = lambda _: None,
            papers: Sequence[dict[str, Any]] = (), left_out: Sequence[dict[str, str]] = (), partly: bool = False, corrected: Sequence[dict[str, Any]] = ()) -> Outcome | None:
    """The procedures and their working paper, or None when they are not all that is asked for. With ``partly``, also when they are
    only some of it: what they carried out is certain, and the reply names the rest as missing (see agent/completion.py).

    ``files`` are the spreadsheets; ``papers`` is every attached file as the document reader gave it ({"name", "payload", "type",
    "problem"}); ``left_out`` names what an uploaded archive held that cannot be used; ``corrected`` the figures the auditor put right."""
    wanted = asked.keys(request)
    papers = [{**p, "payload": documents.put_right(p["name"], p.get("payload") or {}, corrected)} for p in papers]
    if not (files or papers) or not (set(wanted) & PIECES if partly else wanted and set(wanted) <= PIECES):
        return None
    sheets = {name for _, name in files}
    with tempfile.TemporaryDirectory() as tmp:
        for path, name in files:
            safe = re.sub(r"[^\w.\- ]", "_", Path(name).name) or path.name
            shutil.copyfile(path, Path(tmp) / (safe if Path(safe).suffix.lower() == path.suffix.lower() else safe + path.suffix))
        log("Reading your files…")
        data = Inputs(tmp, corrected)
        data.request = request
        team = data.procedures()
        special, used = _on_documents(data, wanted, [p for p in papers if p["name"] not in sheets])
        done = {k for p in special for k in p.covers}
        planned = [p for p in relevant(team, data, request) if set(asked.keys(request)) & (set(p.covers) | set(p.unable))]
        # a piece the listings could not do is not "unable" when an invoice or a statement answered it
        planned = [p for p in planned if set(p.covers) & set(wanted) or not set(p.unable) & set(wanted) <= done]
        planned = special + planned
        if "contents" in wanted:
            planned.insert(0 if wanted[0] == "contents" else len(planned), contents(list(papers), left_out))
        if not planned or not (any(set(p.covers) & set(wanted) for p in planned) if partly else complete(request, planned, [*sheets, *(p["name"] for p in papers)])):
            return None
        for p in planned:
            log(f"{p.agent or 'Audit team'}: {p.title}.")
        outcome = Outcome(procedures=planned)
        outcome.data = data
        if "contents" not in wanted:
            tested = sheets | used
            outcome.unused = [p["name"] for p in papers if p["name"] not in tested]
        on_paper = [p for p in planned if p.kind not in ("contents", "invoice")]  # these two are answered in full in the chat
        if not on_paper:
            return outcome
        outcome.path = _add_procedures(None, on_paper, data, outcome.placed)
        outcome.sheets, outcome.sections = _layout(outcome.path)
        return outcome


def reply(planned: list[Procedure], most: int = 40) -> str:
    """What was found, for the chat: the answer first, then each matter, then what the figures rest on."""
    parts = []
    for p in planned:
        lines = [f"**{p.title}**"]
        if p.answer:
            lines.append(p.answer)
        if p.findings:
            lines += [f"- {f}" for f in p.findings[:most]]
            if len(p.findings) > most:
                lines.append(f"- … and {len(p.findings) - most} more in the working paper.")
        elif p.covers and (p.clear or not p.answer):
            lines.append(p.clear or "Nothing wrong was found.")
        if p.basis:
            lines.append(f"\n_How it was worked out: {p.basis}_")
        lines += [f"\n_Limitation: {text}_" for text in p.limits]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)
