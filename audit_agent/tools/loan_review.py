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
    term("Default interest above contract rate (points)", r"default interest[^.]{0,30}?(\d+(?:\.\d+)?)", _number)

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

    return {"terms": terms, "checks": checks, "interest": interest, "interest_total": total_interest, "points": points}


TERM_COLUMNS = ["Term", "Value", "Source"]
CHECK_COLUMNS = ["Check", "Expected", "Found", "Result"]
INTEREST_COLUMNS = ["No.", "From", "To (due date)", "Days", "Opening principal", "Interest", "Principal", "Total due"]
POINT_COLUMNS = ["No.", "Topic", "Observation", "Source", "Reviewer remarks"]
INTEREST_NOTE = ("Interest on opening principal from the previous due date (first from disbursement), including the first day and "
                 "excluding the payment date. Assumes payment on each due date; business-day shifts are not applied.")


def chat_summary(filename: str, result: dict[str, Any]) -> str:
    lines = [f"**Loan review: {filename}**", "", "**Key terms**"]
    lines += [f"- {name}: {value}" + (f" ({where})" if where else "") for name, value, where in result["terms"]]
    lines += ["", "**Arithmetic checks**"]
    lines += [f"- {name}: **{outcome}** (expected {expected}; found {found})" for name, expected, found, outcome in result["checks"]]
    if result["interest_total"] is not None:
        lines += ["", f"**Recalculated interest over {len(result['interest'])} instalments: {result['interest_total']}**", INTEREST_NOTE]
    lines += ["", "**Points for your attention**"]
    lines += [f"{n}. {topic}: {observation} ({where})" for n, topic, observation, where, _ in result["points"]] or ["None found."]
    lines += ["", "These are rule-based checks for a reviewer to confirm, not legal advice. Ask for this in Excel or Word to get the full tables."]
    return "\n".join(lines)
