"""Checked review of a loan agreement: key terms, arithmetic, recalculated interest and points for the reviewer.

Everything is read from the document's own clauses and tables and recalculated here; no model is involved.
A figure the document does not state clearly is reported as not checked, never guessed.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any

from audit_agent.tools import clause_register

_AMT = r"(?:NPR|NRs\.?|INR|Rs\.?|USD|EUR|GBP)\s?(\d[\d,]*(?:\.\d+)?)"
_DAY = r"(\d{1,2}(?:st|nd|rd|th)?\s+[A-Z][a-z]+,?\s+\d{4})"


class Money(float):
    """A number in Excel, a grouped figure everywhere else."""

    def __str__(self) -> str:
        return f"{float(self):,.2f}"


def _number(text: Any) -> float | None:
    cleaned = re.sub(r"[^\d.\-]", "", str(text or "").replace(",", ""))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _date(text: str) -> date | None:
    cleaned = re.sub(r"(?<=\d)(?:st|nd|rd|th)|,", "", " ".join(str(text or "").split()))
    for pattern in ("%d %B %Y", "%d %b %Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(cleaned, pattern).date()
        except ValueError:
            continue
    return None


def _show(day: date | None) -> str:
    return f"{day.day} {day:%B %Y}" if day else ""


def is_loan(document: dict[str, Any]) -> bool:
    text = " ".join(line for line, _, _ in clause_register._lines(document)).casefold()
    return all(word in text for word in ("interest", "borrower")) and ("loan" in text or "facility" in text)


def _ref(clause: dict[str, Any]) -> str:
    where = f"Clause {clause['number']}" if clause["number"] else (clause["heading"].title() or "Document")
    return f"{where}, page {clause['page']}" if clause.get("page") else where


class _Text:
    def __init__(self, clauses: list[dict[str, Any]]) -> None:
        self.clauses = clauses

    def find(self, pattern: str, skip: str = "") -> tuple[re.Match[str], dict[str, Any]] | None:
        for clause in self.clauses:
            for sentence in re.split(r"(?<=[.;])\s+(?=[A-Z(])", clause["text"]):
                if skip and re.search(skip, sentence, re.I):
                    continue
                match = re.search(pattern, sentence, re.I)
                if match:
                    return match, clause
        return None


def _schedule(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows of the repayment table: due date, principal and closing balance."""
    for table in document.get("tables") or []:
        headers = [str(h).casefold() for h in table.get("headers") or []]

        def column(*words: str, without: str = "") -> int | None:
            return next((i for i, h in enumerate(headers) if any(w in h for w in words) and not (without and without in h)), None)

        when, principal = column("due date", "date"), column("principal", "instal", without="closing")
        closing = column("closing", "balance", "outstanding")
        if principal == column("instalment") and column("principal", without="closing") is not None:
            principal = column("principal", without="closing")
        if when is None or principal is None:
            continue
        rows = []
        for row in table.get("rows") or []:
            cells = [cell.get("raw_value") for cell in row.get("cells") or []]
            if len(cells) <= max(when, principal) or _date(cells[when]) is None:
                continue
            rows.append({"due": _date(cells[when]), "principal": _number(cells[principal]),
                         "closing": _number(cells[closing]) if closing is not None and closing < len(cells) else None})
        if rows:
            return rows
    return []


def _security_value(document: dict[str, Any]) -> float | None:
    for table in document.get("tables") or []:
        headers = [str(h).casefold() for h in table.get("headers") or []]
        index = next((i for i, h in enumerate(headers) if "value" in h), None)
        if index is None:
            continue
        values = [_number((row.get("cells") or [])[index].get("raw_value")) for row in table.get("rows") or []
                  if len(row.get("cells") or []) > index]
        if values and all(v is not None for v in values):
            return sum(values)
    return None


# ---------------------------------------------------------------- what the document says, statement by statement

_QUALIFIED = re.compile(r"\b(?:default|penal|overdue|additional|spread|margin|prepay\w*|pre-?closure|foreclos\w*|commitment|processing|delay\w*|concession\w*|subsid\w*)\b", re.I)
_SAME = [("extra", r"default|penal|overdue|additional|delay"), ("spread", r"spread|margin"), ("prepay", r"prepay|pre-?closure|foreclos")]


def _qualifiers(text: str) -> set[str]:
    """What sets a figure apart from the plain one: penal and default interest are one kind, a prepayment charge another."""
    return {next((name for name, words in _SAME if re.match(words, w, re.I)), w.casefold()) for w in _QUALIFIED.findall(text)}


_PERIODS = {"month": "months", "day": "days", "year": "years", "week": "weeks"}


def _figures(text: str) -> dict[str, list[float]]:
    """The figures in a statement by what they measure: percent, money, months, days, years, instalments, times."""
    out: dict[str, list[float]] = {}
    rest = text

    def take(kind: str, pattern: str) -> None:
        nonlocal rest
        for m in re.finditer(pattern, rest, re.I):
            value = _number(m.group(1))
            if value is not None:
                out.setdefault(kind, []).append(value)
        rest = re.sub(pattern, " ", rest, flags=re.I)

    take("percent", r"(\d+(?:\.\d+)?)\s?(?:%|per\s?cent)")
    take("money", _AMT)
    take("instalments", r"\b(\d{1,3})\s+(?:equal\s+|equated\s+|consecutive\s+|structured\s+|ballooning\s+){0,3}(?:monthly|quarterly|half[- ]yearly|yearly|annual|instal?ments?|emis?\b)")
    for word, kind in _PERIODS.items():
        take(kind, rf"\b(\d{{1,4}})(?:\s*\([a-z -]+\))?[\s-]+(?:calendar\s+|business\s+|working\s+)?{word}s?\b")
    take("times", r"(?<![\d.,/-])(\d{1,2}\.\d{1,2})(?:\s*(?::\s*1(?:\.0+)?|times|x)\b)?(?![\d.]*\d)")
    return out


_KIND = {"percent": "%", "instalments": " instalments", "times": "", "months": " months", "days": " days", "years": " years", "weeks": " weeks"}


def _say(value: float, kind: str) -> str:
    return f"{value:,.2f}" if kind == "money" else f"{value:.2f}" if kind == "times" else f"{value:g}{_KIND[kind]}"


_SMALL = frozenset("of the and or a an in on for to per number no rate amount total annum p.a pa term item details value minimum maximum min max is be shall by with any".split())


def _stems(text: str) -> set[str]:
    return {re.sub(r"(?:ies|s|ing|ed)$", "", w) for w in re.findall(r"[a-z]{3,}", text.casefold()) if w not in _SMALL}


def _sentences(clauses: list[dict[str, Any]], whole: bool = False) -> list[dict[str, Any]]:
    """Every sentence with its place; ``whole`` keeps "(a) …; (b) …" in one piece."""
    out = []
    for clause in clauses:
        for sentence in re.split(r"(?<=[.])\s+(?=[A-Z(])" if whole else r"(?<=[.;])\s+(?=[A-Z(])", clause["text"]):
            if sentence.strip():
                out.append({"text": sentence.strip(), "ref": _ref(clause), "heading": clause["heading"] or ""})
    return out


def _listed_terms(document: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows of a schedule of terms ("Rate of interest | 9.75% per annum"): label, value and where they stand."""
    out = []
    for number, table in enumerate(document.get("tables") or [], 1):
        rows = [[str(cell.get("raw_value") or "").strip() for cell in row.get("cells") or []] for row in table.get("rows") or []]
        rows = [[c for c in row if c] for row in rows]
        if not rows or sum(len(row) == 2 for row in rows) < 0.7 * len(rows):
            continue
        name = str((table.get("source_location") or {}).get("section") or "").split(" / ")[-1] or f"Table {number}"
        out += [{"label": row[0], "value": row[1], "ref": name.split(":")[0].strip()} for row in rows
                if len(row) == 2 and re.search(r"[A-Za-z]{3,}", row[0]) and _date(row[0]) is None]
    return out


def conflicts(document: dict[str, Any], clauses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The same matter stated with two figures: a schedule of terms against the clauses, and one clause against another."""
    sentences, found, compared = _sentences(clauses), [], 0
    for row in _listed_terms(document):
        label, figures = _stems(row["label"]), _figures(row["value"])
        special = _qualifiers(row["label"])
        if not label:
            continue
        for kind, values in figures.items():
            near = []
            for order, line in enumerate(sentences):
                shared = len(label & _stems(f"{line['heading']} {line['text']}"))
                theirs = _figures(line["text"]).get(kind)
                if theirs and shared * 2 >= len(label) and special <= _qualifiers(line["text"]):
                    other = _qualifiers(line["text"]) - special
                    near.append(((not (label & _stems(line["heading"])), len(other), -shared, order), line, theirs))
            if not near:
                continue
            compared += 1
            if any(abs(v - t) < 1e-6 for v in values[:1] for _, _, theirs in near for t in theirs):
                continue
            _, line, theirs = min(near, key=lambda x: x[0])
            found.append({"about": row["label"], "one": _say(theirs[0], kind), "where_one": line["ref"], "other": _say(values[0], kind), "where_other": row["ref"],
                          "quote": line["text"]})
    for about, wanted, kind, skip in (("Interest rate", r"\binterest\b[^.]{0,60}?\b(?:at|of|is|be)\b|rate\s+of\s+interest", "percent", True), ("Default interest", r"\b(?:default|penal|overdue)\s+interest", "percent", False),
                                      ("Moratorium", r"\bmoratorium\b", "months", False), ("Number of instalments", r"\binstal?ments?\b", "instalments", False)):
        stated = [(line, _figures(line["text"])[kind][0]) for line in sentences if re.search(wanted, line["text"], re.I) and not (skip and re.search(r"default|penal|overdue", line["text"], re.I))
                  and _figures(line["text"]).get(kind)]
        for line, value in stated[1:]:
            compared += 1
            if abs(value - stated[0][1]) > 1e-6 and line["ref"] != stated[0][0]["ref"]:
                found.append({"about": about, "one": _say(stated[0][1], kind), "where_one": stated[0][0]["ref"], "other": _say(value, kind), "where_other": line["ref"], "quote": line["text"]})
    for row in found:
        row["compared"] = compared
    return found


_LIMIT = re.compile(r"not\s+(?:be\s+)?(?:less|more|lower|higher|exceed\w*|fall)|at\s+least|at\s+most|minimum|maximum|not\s+exceed|(?:less|more|higher|lower|greater)\s+than|below|above", re.I)
_MEASURE = re.compile(r"\bratio\b|coverage|\bcover\b|net\s*worth|\bdscr\b|\bfacr\b|\biscr\b|leverage|gearing|ebitda|debt[\s/:-]+(?:to[\s-]+)?equity|\btol\b", re.I)


def _limbs(text: str) -> list[str]:
    """(a), (b), (c) of a clause as sentences of their own."""
    parts = re.split(r"\s*\((?:[a-h]|i{1,3}|iv|v|vi)\)\s+", text)
    return [re.sub(r"[;,]?\s*(?:and|or)?\s*$", "", x).strip(" ;,.") for x in parts[1:]] if len(parts) > 2 else [text.strip()]


def covenants(clauses: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Financial covenants in the document's own words: a measure with its limit."""
    out = []
    for line in _sentences(clauses, whole=True):
        if re.search(r"\bdefault\b", line["heading"], re.I) or not (_MEASURE.search(line["text"]) and _LIMIT.search(line["text"])):
            continue
        out += [(limb[:1].upper() + limb[1:], line["ref"]) for limb in _limbs(line["text"]) if _MEASURE.search(limb) and re.search(r"\d", limb)]
    return list(dict.fromkeys(out))


def on_default(clauses: list[dict[str, Any]]) -> dict[str, list[tuple[str, str]]]:
    """{"events": what counts as default, "consequences": what the lender may then do}, quoted."""
    out: dict[str, list[tuple[str, str]]] = {"events": [], "consequences": []}
    power = re.compile(r"\b(?:lender|bank|financier|agent|trustee)s?\b.{0,60}\b(?:may|shall\s+(?:be\s+entitled|have\s+the\s+right)|is\s+entitled|can)\b|\brecall|accelerat|"
                       r"\b(?:becomes?|shall\s+become|declared?)\b.{0,30}\bdue\b|\b(?:default|penal)\s+interest\b|\benforce", re.I)
    for line in _sentences(clauses):
        about = re.search(r"\bdefaults?\b", f"{line['heading']} {line['text']}", re.I) or re.search(r"\b(?:penal|overdue)\s+interest", line["text"], re.I)
        if not about:
            continue
        side = "consequences" if power.search(line["text"]) else "events" if re.search(r"events?\s+of\s+default|\bdefault\b", line["heading"] + " " + line["text"], re.I) else ""
        if side:
            out[side].append((line["text"], line["ref"]))
    return out


def _quoted_terms(clauses: list[dict[str, Any]]) -> list[list[Any]]:
    """Terms that are words rather than one figure, quoted: the parties, the security, the repayment, what must be reported."""
    out: list[list[Any]] = []
    lines = _sentences(clauses, whole=True)
    everything = " ".join(line["text"] for line in lines)
    for role in ("Lender", "Borrower", "Guarantor"):
        m = re.search(rf"([A-Z][\w&.,'’() -]{{3,90}}?)\s*(?:,[^(]{{0,120}})?\(\s*(?:hereinafter[^\"“']{{0,60}})?(?:the\s+)?[\"“”'‘’]*(?:the\s+)?{role}s?\b", everything)
        if m:
            name = re.split(r"\b(?:between|and|among|by)\s+(?=[A-Z])", m.group(1))[-1].strip(" ,")
            out.append([role, name, next((line["ref"] for line in lines if name in line["text"]), "")])
    for name, wanted, without in (("Security", r"\bsecured\s+by\b|hypothecat|\bmortgage\b|\bpledge\b|\bpersonal\s+guarantee|corporate\s+guarantee|first\s+charge", r"\bdefault\b"),
                                  ("Drawdown", r"\b(?:drawn|draw-?down|disbursed|availed)\b.{0,80}\b(?:on\s+or\s+before|tranche|within|against)\b", r"\bmoratorium\b|default"),
                                  ("Repayment", r"\brepa(?:id|y|yable)\b.{0,80}\binstal?ments?\b|\bmoratorium\b", r"\bdefault\b"),
                                  ("Prepayment", r"\bpre-?pay(?:ment)?\b|\bpre-?clos", r"\bdefault\b"),
                                  ("Information to be given", r"\b(?:submit|furnish|provide|deliver)\b.{0,120}\b(?:statements?|certificates?|returns?|reports?)\b", r"\bdefault\b")):
        hits = [line for line in lines if re.search(wanted, line["text"], re.I) and not re.search(without, line["text"], re.I)]
        out += [[name, line["text"], line["ref"]] for line in hits[:2]]
    return out


_EXPECTED = [("Confidentiality", r"confidential"), ("Assignment or transfer", r"\bassign(?:ment|ed)?\b|novat"),
             ("Force majeure", r"force majeure"), ("Indemnity", r"indemnif|indemnity"),
             ("Cross-default", r"cross[- ]default"), ("Financial covenant ratios", r"ratio\b|DSCR|debt service|gearing"),
             ("Taxes or withholding on payments", r"withholding|gross[- ]up|free of (?:any )?tax"),
             ("Right of set-off", r"set[- ]off")]


def review(document: dict[str, Any]) -> dict[str, Any]:
    """``{terms, checks, interest, interest_total, points}``; each a list of rows ready for a table."""
    clauses = clause_register.clauses(document)[0]
    text = _Text(clauses)
    terms: list[list[Any]] = []
    checks: list[list[Any]] = []
    points: list[list[Any]] = []

    def term(name: str, pattern: str, convert: Any = str, skip: str = "") -> Any:
        found = text.find(pattern, skip)
        if not found:
            terms.append([name, "Not found", ""])
            return None
        value = convert(found[0].group(1))
        if value is None:
            terms.append([name, found[0].group(1), _ref(found[1])])
            return None
        terms.append([name, _show(value) if isinstance(value, date) else value, _ref(found[1])])
        return value

    money = lambda raw: Money(_number(raw)) if _number(raw) is not None else None
    facility = term("Facility amount", rf"(?:loan|facility)[^.]{{0,60}}?\bof\s+{_AMT}", money)
    rate = term("Interest rate (% per year)", r"interest[^%]{0,60}?(\d+(?:\.\d+)?)\s?(?:%|per\s?cent)", _number,
                skip=r"default|penal")
    basis = term("Day-count basis (days in year)", r"(?:/|actual[^.]{0,30}?)(36[05])\b", lambda r: int(r))
    disbursed = term("Disbursement date", rf"disburs[^.]{{0,40}}?\bon\s+{_DAY}", _date)
    maturity = term("Maturity date", rf"maturity[^.]{{0,30}}?{_DAY}", _date)
    count = term("Number of instalments", r"\b(\d{1,3})\s+(?:\w+\s+){0,2}?instal?ments", lambda r: int(r))
    instalment = term("Instalment amount", rf"instal?ments?\s+of\s+{_AMT}", money)
    first = term("First instalment date", rf"first instal?ment\W+(?:\w+\s+){{0,3}}?{_DAY}", _date)
    final = term("Final instalment date", rf"final instal?ment\W+(?:\w+\s+){{0,3}}?{_DAY}", _date)
    fee = term("Arrangement fee", rf"(?:arrangement|processing|origination)\s+fee\b[^.]{{0,30}}?{_AMT}", money)
    term("Default interest above contract rate (points)", r"(?:default|penal|overdue) interest[^.]{0,30}?(\d+(?:\.\d+)?)", _number)

    def check(name: str, expected: Any, found: Any, ok: bool | None) -> None:
        checks.append([name, expected, found, "Not checked" if ok is None else ("Agrees" if ok else "DOES NOT AGREE")])

    def same(name: str, expected: Any, found: Any) -> None:
        if expected is None or found is None:
            check(name, "" if expected is None else expected, "" if found is None else found, None)
        else:
            show = (lambda v: _show(v)) if isinstance(expected, date) else (lambda v: v)
            check(name, show(expected), show(found), abs(expected - found) < 0.01 if isinstance(expected, (int, float)) else expected == found)

    rows = _schedule(document)
    if not rows:
        checks.append(["Repayment schedule", "A table of due dates and principal", "No readable schedule table", "Not checked"])
    else:
        principals = [r["principal"] for r in rows]
        complete = all(p is not None for p in principals)
        total = Money(sum(principals)) if complete else None
        same("Schedule rows against stated number of instalments", count, len(rows))
        if instalment is not None and complete:
            wrong = [i for i, p in enumerate(principals, 1) if abs(p - instalment) >= 0.01]
            check("Every instalment equals the stated amount", instalment,
                  f"{len(wrong)} different (rows {', '.join(map(str, wrong[:8]))})" if wrong else "All rows equal", not wrong)
        same("Total principal in schedule against facility", facility, total)
        if facility is not None and complete and all(r["closing"] is not None for r in rows):
            balance, wrong = float(facility), []
            for i, row in enumerate(rows, 1):
                balance -= row["principal"]
                if abs(balance - row["closing"]) >= 0.01:
                    wrong.append(i)
                    balance = row["closing"]
            check("Closing balance rolls forward row by row", "Opening less principal",
                  f"Breaks at rows {', '.join(map(str, wrong[:8]))}" if wrong else "Every row agrees", not wrong)
            same("Balance after the last instalment", Money(0), Money(rows[-1]["closing"]))
        same("First due date in schedule against agreement", first, rows[0]["due"])
        same("Last due date in schedule against agreement", final, rows[-1]["due"])
        same("Last due date against maturity date", maturity, rows[-1]["due"])

    allocations = [_number(m) for clause in clauses for m in re.findall(rf"{_AMT}\s+shall\s+(?:fund|be used|finance)", clause["text"], re.I)]
    if allocations and facility is not None:
        same("Purpose allocations add up to the facility", facility, Money(sum(allocations)))
    if fee is not None and facility:
        checks.append(["Arrangement fee as % of facility", "", f"{fee / facility * 100:.2f}%", "Calculated"])
    security = _security_value(document)
    if security is not None and facility:
        checks.append(["Scheduled security value against facility", facility, f"{Money(security)} ({security / facility * 100:.1f}%)", "Calculated"])

    interest: list[list[Any]] = []
    total_interest = None
    if rows and facility is not None and rate is not None and basis and disbursed and all(r["principal"] is not None for r in rows):
        opening, start, running = float(facility), disbursed, 0.0
        for number, row in enumerate(rows, 1):
            days = (row["due"] - start).days
            amount = round(opening * rate / 100 * days / basis, 2)
            running += amount
            interest.append([number, _show(start), _show(row["due"]), days, Money(opening), Money(amount),
                             Money(row["principal"]), Money(amount + row["principal"])])
            opening, start = opening - row["principal"], row["due"]
        total_interest = Money(running)

    def point(topic: str, observation: str, reference: str) -> None:
        points.append([len(points) + 1, topic, observation, reference, ""])

    for row in checks:
        if row[3] == "DOES NOT AGREE":
            point("Figures", f"{row[0]}: expected {row[1]}, found {row[2]}.", "Arithmetic checks")
    for clause in clauses:
        wording = clause["text"]
        if re.search(r"signature\s*:\s*(?:\||_{3,}|date\b|$)", wording, re.I):
            point("Execution", "Signature and date fields are blank in this copy. Obtain the signed agreement.", _ref(clause))
            break
    marked = next((c for c in clauses if re.search(r"\bsynthetic\b|not for execution|\bspecimen (?:copy|document|agreement)\b|"
                                                   r"\bdraft (?:agreement|copy|for)|^draft\b", f"{c['heading']} {c['text']}", re.I)), None)
    if marked:
        point("Status of document", "The document is marked as draft, specimen or test material. Confirm this is the executed version.", _ref(marked))
    for topic, pattern in (("Security", r"no personal guarantee|no mortgage"), ("Prepayment", r"no prepayment (?:premium|penalty)"),
                           ("Conditions precedent", r"before disbursement")):
        found = text.find(pattern)
        if found:
            note = {"Security": "Recourse is limited as stated: " + found[1]["text"],
                    "Prepayment": "The borrower may prepay without premium or penalty.",
                    "Conditions precedent": "Obtain evidence that each condition was met before disbursement: " + found[1]["text"]}[topic]
            point(topic, note, _ref(found[1]))
    registered = text.find(r"subject to (?:creation|registration)|perfection")
    if registered:
        point("Security", "Obtain evidence that the security is created, registered and perfected.", _ref(registered[1]))
    everything = " ".join(c["heading"] + " " + c["text"] for c in clauses)
    for name, pattern in _EXPECTED:
        if not re.search(pattern, everything, re.I):
            point("Possible gap", f"No wording found for: {name}. Confirm whether it is needed.", "Whole document")

    known = [(name, value) for name, value, _ in terms if value != "Not found"]
    for row in _listed_terms(document):  # a term only the schedule gives ("Processing fee")
        figures = [v for values in _figures(row["value"]).values() for v in values]
        if not any(_stems(row["label"]) & _stems(name) or isinstance(value, (int, float)) and float(value) in figures for name, value in known):
            terms.append([row["label"], row["value"], row["ref"]])
            terms[:] = [t for t in terms if t[1] != "Not found" or not re.findall(r"\w+", t[0])[-1:] == re.findall(r"\w+", row["label"])[-1:]]  # "arrangement fee" is there as "Processing fee"
    disagree = conflicts(document, clauses)
    for row in disagree:
        point("Conflict", f"{row['about']}: {row['where_one']} says {row['one']}, {row['where_other']} says {row['other']}.", f"{row['where_one']}; {row['where_other']}")
    return {"terms": terms, "checks": checks, "interest": interest, "interest_total": total_interest, "points": points,
            "quoted": _quoted_terms(clauses), "covenants": covenants(clauses), "default": on_default(clauses), "conflicts": disagree}


TERM_COLUMNS = ["Term", "Value", "Source"]
CHECK_COLUMNS = ["Check", "Expected", "Found", "Result"]
INTEREST_COLUMNS = ["No.", "From", "To (due date)", "Days", "Opening principal", "Interest", "Principal", "Total due"]
POINT_COLUMNS = ["No.", "Topic", "Observation", "Source", "Reviewer remarks"]
INTEREST_NOTE = ("Interest on opening principal from the previous due date (first from disbursement), including the first day and "
                 "excluding the payment date. Assumes payment on each due date; business-day shifts are not applied.")


# What the review speaks about, in words: a message that asks for anything else is told so.
SUBJECTS = ("loan facility term agreement clause lender borrower bank interest rate default penal repayment repay instalment installment emi schedule moratorium security prepayment fee "
            "drawdown tenure maturity principal covenant ratio financial calculation arithmetic risk red flag gap point attention audit file")
PIECES = ("key_terms", "covenants", "on_default", "inconsistencies")


def performed(result: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """(pieces the review carried out, pieces it could not with the reason)."""
    done, unable = [], {}
    if any(value != "Not found" for _, value, _ in result["terms"]) or result["quoted"]:
        done.append("key_terms")
    else:
        unable["key_terms"] = "none of the usual terms could be read in this document"
    for piece, found, why in (("covenants", result["covenants"], "no clause with a financial ratio or limit was found"),
                              ("on_default", result["default"]["events"] or result["default"]["consequences"], "no clause on default was found")):
        if found:
            done.append(piece)
        else:
            unable[piece] = f"{why}, so please look for it yourself"
    return done + ["inconsistencies"], unable


def chat_summary(filename: str, result: dict[str, Any], wanted: tuple[str, ...] | list[str] = ()) -> str:
    """The review for the chat. ``wanted`` names the pieces asked for; without it the whole review is shown."""
    def show(piece: str) -> bool:
        return not wanted or piece in wanted
    lines = [f"**Loan review: {filename}**"]
    if show("key_terms"):
        lines += ["", "**Key terms**"]
        named = [row for row in result["quoted"] if row[0] in ("Lender", "Borrower", "Guarantor")]
        rest = [row for row in result["quoted"] if row not in named]
        lines += [f"- {name}: {value}" + (f" ({where})" if where else "") for name, value, where in
                  [*named, *(row for row in result["terms"] if row[1] != "Not found"), *([a, f"“{b}”", c] for a, b, c in rest)]]
        absent = [name for name, value, _ in result["terms"] if value == "Not found"]
        if absent:
            lines.append(f"- Not found in the document: {', '.join(name[:1].lower() + name[1:] for name in absent)}")
    if show("covenants"):
        lines += ["", "**Financial covenants**"]
        lines += [f"- {text} ({where})" for text, where in result["covenants"]] or ["None was found."]
    if show("on_default"):
        lines += ["", "**What happens on default**"]
        lines += [f"- What counts as default: “{text}” ({where})" for text, where in result["default"]["events"]]
        lines += [f"- What the lender may do: “{text}” ({where})" for text, where in result["default"]["consequences"]]
        if not result["default"]["events"] and not result["default"]["consequences"]:
            lines.append("No clause on default was found.")
    if show("inconsistencies"):
        lines += ["", "**What does not agree inside the document**"]
        wrong = [f"- {row['about']}: {row['where_one']} says **{row['one']}**, but {row['where_other']} says **{row['other']}**." for row in result["conflicts"]]
        wrong += [f"- {name}: expected {expected}, found {found}." for name, expected, found, outcome in result["checks"] if outcome == "DOES NOT AGREE"]
        lines += wrong or ["No figure is stated in two different ways."]
        lines.append("This compares the figures, dates and periods that are stated more than once; differences of wording need a reader.")
    if wanted:
        return "\n".join(lines)
    lines += ["", "**Arithmetic checks**"]
    lines += [f"- {name}: **{outcome}** (expected {expected}; found {found})" for name, expected, found, outcome in result["checks"]]
    if result["interest_total"] is not None:
        lines += ["", f"**Recalculated interest over {len(result['interest'])} instalments: {result['interest_total']}**", INTEREST_NOTE]
    lines += ["", "**Points for your attention**"]
    lines += [f"{n}. {topic}: {observation} ({where})" for n, topic, observation, where, _ in result["points"]] or ["None found."]
    lines += ["", "These are rule-based checks for a reviewer to confirm, not legal advice. Ask for this in Excel or Word to get the full tables."]
    return "\n".join(lines)
