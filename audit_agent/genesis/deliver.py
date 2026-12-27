"""What the user gets from an assignment: a reply in plain words and a workbook of the work that was really done.

Both are written from the record of the run (mind.Done), never by a model, so neither can say more than was executed.
"""

from __future__ import annotations

import datetime as dt
import re
from pathlib import Path
from typing import Any

from audit_agent.genesis.contracts import Status
from audit_agent.genesis.evidence import Evidence
from audit_agent.workpapers.wp import Book

STATUS = {Status.VERIFIED: "Confirmed by a second working", Status.REQUIRES_REVIEW: "Needs your check", Status.PARTIAL: "Partly done",
          Status.UNRESOLVED: "Could not be done", Status.BLOCKED: "Not done", Status.CANCELLED: "Stopped"}


def _money(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.2f}"


def _where(record: dict[str, Any], step: Any, evidence: Evidence) -> str:
    frame = evidence.frames.get(step.table)
    row = next((record[k] for k in ("_row", "_row_x") if record.get(k)), None)
    return f"{frame.source} row {int(row)}" if frame and isinstance(row, (int, float)) else (frame.source if frame else "")


def _rules(step: Any, evidence: Evidence) -> list[Any]:
    return [r for r in evidence.rules if r.id in step.basis]


def repeats(step: Any) -> bool:
    """Whether a test did raise records, all of them reported under another test."""
    return not step.exceptions and any(x in step.note for x in ("Same exceptions as", "Records already raised in"))


def _heading(column: str, evidence: Evidence) -> str:
    """A column brought in from another table, by its own name and the sheet it comes from."""
    table, _, own = column.partition(": ")
    frame = evidence.frames.get(table)
    return f"{own[:1].upper()}{own[1:]} ({frame.source.split('›')[-1].strip()})" if own and frame else column


def _reason(e: dict[str, Any]) -> str:
    """The reason as a person would write it: dates and amounts out of a program's raw form."""
    text = re.sub(r"\s+", " ", str(e.get("why", ""))).strip().rstrip(".")
    text = re.sub(r"\b(\d+) days?,? 0?0:00:00(?: days?\b)?", r"\1 days", text)
    text = re.sub(r"\b(\d{4})-(\d\d)-(\d\d)(?:[ T]00:00:00(?:\.0+)?)?(?![\d:])", lambda m: _day(m.group()), text)
    return re.sub(r"(?<![\w.,/-])\d+\.\d+(?![\w.,/-]*\d)", lambda m: _amount(m.group()), text)


def _amount(text: str) -> str:
    """12.5 hours or rule 4.2 stay as they are; 245000.0 and 144.230769 are how a program prints an amount."""
    value = float(text)
    return _money(round(value, 2)) if value >= 1000 or value.is_integer() or len(text.split(".")[1]) > 2 else text


def _day(text: str) -> str:
    try:
        return f"{dt.date.fromisoformat(text[:10]):%d %b %Y}"
    except ValueError:
        return text


def reply(done: Any, evidence: Evidence) -> str:
    out: list[str] = []
    if done.answers:
        out += [f"- **{a['label'][:1].upper() + a['label'][1:]}: {_money(a['value'])}**" for a in done.answers if "group" not in a]
        if done.on_the_way:
            out.append("\nOn the way to it, in both workings:")
            out += [f"- {x['label']}: {_money(round(x['value'], 2))}" for x in done.on_the_way]
        for group in dict.fromkeys(a["group"] for a in done.answers if "group" in a):
            rows = [a for a in done.answers if a.get("group") == group]
            out.append(f"\n**{group}** ({len(rows)}, {_money(round(sum(a['value'] for a in rows), 2))} in all)")
            out += [f"- {a['label'].split(': ', 1)[-1]}: {_money(round(a['value'], 2))}" for a in rows[:25]]
            if len(rows) > 25:
                out.append(f"- and {len(rows) - 25} more in the workbook")
        rests = list({r.id: r for s in done.steps if s.kind == "figure" for r in _rules(s, evidence)}.values())
        if rests:
            out.append("\nWorked out from:")
            out += [f"- {r.source}: \"{r.text}\"" for r in rests[:6]]
    tests = [s for s in done.steps if s.kind != "figure"]
    if tests:
        found = [s for s in tests if s.exceptions]
        rows = {str(e["item"]) for s in found for e in s.exceptions}
        if out:
            out.append("")
        out.append(f"**{len(rows)} exception{'s' * (len(rows) != 1)} found.**" if found else
                   "**No confirmed exception.**")
        for s in found:
            out.append(f"\n**{s.question.rstrip('?.')}**" + "".join(f"  \n*{r.source}: \"{r.text}\"*" for r in _rules(s, evidence)[:1]))
            for e in s.exceptions[:15]:
                money = f", {_money(e['amount'])}" if e.get("amount") is not None else ""
                out.append(f"- {e['item']}{_name_of(e)}: {_reason(e)}{money} ({_where(e['record'], s, evidence)})")
            if len(s.exceptions) > 15:
                out.append(f"- and {len(s.exceptions) - 15} more in the workbook")
        clear = [s for s in tests if s.status == Status.VERIFIED and not s.exceptions]
        for title, these in (("Tested, nothing found", [s for s in clear if not repeats(s)]),
                             ("Tested, only records already listed above", [s for s in clear if repeats(s)])):
            if these:
                out.append(f"\n**{title}:** " + "; ".join(s.question.rstrip("?.") + (f" ({s.tested} rows)" if s.tested else "") for s in these) + ".")
    check = []
    for s in done.steps:
        for d in s.disputed:
            if "values" in d:
                check.append(f"{d['label']}: separate workings gave {' and '.join(_money(v) for v in d['values'])}")
        items = [str(d["item"]) for d in s.disputed if "item" in d]
        if items:
            check.append(f"{s.question.rstrip('?.')}: only one working raised {', '.join(items[:10])}" + (f" and {len(items) - 10} more" if len(items) > 10 else ""))
        if s.status in (Status.UNRESOLVED, Status.BLOCKED, Status.CANCELLED, Status.PARTIAL):
            check.append(f"{s.question.rstrip('?.')}: not completed")
    if check:
        out.append("\n**Needs your check** (not confirmed):")
        out += [f"- {c}" for c in check]
    if done.limitations:
        out.append("\n**Could not be settled from these files:**")
        out += [f"- {x}" for x in done.limitations[:6]]
    return "\n".join(out).strip()


def _name_of(e: dict[str, Any]) -> str:
    """A person's or party's name beside a code, when the row has one."""
    item = str(e["item"])
    for k, v in e["record"].items():
        if isinstance(v, str) and v != item and re.search(r"\b(?:name|party|employee|vendor|customer|supplier|donor|member|client)\b", k, re.I) \
                and not re.search(r"\d", v) and len(v) < 60:
            return f" {v}"
    return ""


def workbook(done: Any, evidence: Evidence, path: Path) -> Path:
    b = Book()
    b.new_sheet("Summary", ["Summary of work", done.objective or "Assignment"], first=True)
    if done.answers:
        b.table(["Figure", "Amount", "Workings that agree"], [[a["label"], a["value"], f"{a['agree']} of {a['of']}"] for a in done.answers],
                widths=[60, 20, 20])
    b.table(["Ref", "Work done", "Rows tested", "Exceptions", "State"],
            [[s.id, s.question, s.tested or None, len(s.exceptions) if s.kind != "figure" else None, STATUS.get(s.status, s.status.value)] for s in done.steps],
            widths=[60, 60, 14, 14, 32])
    b.text("Sources", bold=True)
    for f in evidence.frames.values():
        b.text(f"{f.source}: {len(f.df)} rows" + (" (a hidden sheet)" if f.hidden else ""))
    for source in dict.fromkeys(r.source.split(" paragraph ")[0].split(" page ")[0] for r in evidence.rules):
        if not any(source.startswith(f.source) for f in evidence.frames.values()):
            b.text(source)
    b.row += 1
    if done.limitations:
        b.text("What these files do not settle", bold=True)
        for x in done.limitations:
            b.text(x)
        b.row += 1
    b.sign_off()
    raised = [(s, e) for s in done.steps for e in s.exceptions]
    if raised:
        b.new_sheet("Exceptions", ["Exceptions", "Each was reached by two separate workings, or read by the engine from the tables themselves"])
        b.table(["Ref", "Item", "Name", "Why", "Amount", "Source"],
                [[s.id, str(e["item"]), _name_of(e).strip(), _reason(e), e.get("amount"), _where(e["record"], s, evidence)] for s, e in raised],
                widths=[60, 22, 26, 60, 16, 46])
    unsure = [(s, d) for s in done.steps for d in s.disputed]
    if unsure:
        b.new_sheet("To check", ["Points on which the workings differ", "None of these is a finding until someone has looked at it"])
        b.table(["Ref", "Item", "What was said", "Source"],
                [[s.id, str(d.get("item") or d.get("label")), _reason(d) if "item" in d else " / ".join(_money(v) for v in d["values"]),
                  _where(d.get("record", {}), s, evidence)] for s, d in unsure], widths=[60, 26, 60, 46])
    for s in done.steps:
        working = max((w for w in s.workings if w["result"]), key=lambda w: bool(w["result"]["schedules"]), default=None)
        b.new_sheet(f"{s.id} {re.sub(r'[^0-9A-Za-z ]', ' ', s.question)}"[:31].strip(), [s.question])
        for label, text in (("Method", s.how), ("State", STATUS.get(s.status, s.status.value) + (f". {s.note}" if s.note else ""))):
            if text:
                b.text(f"{label}: {text}")
        for r in _rules(s, evidence):
            b.text(f"{r.source}: \"{r.text}\"")
        b.row += 1
        for table in (working["result"]["schedules"] if working else [])[:3]:
            b.text(table["title"], bold=True)
            keep = [i for i, c in enumerate(table["columns"]) if not c.startswith("_row") and c not in ("index", "level_0")]
            numeric = [n + 1 for n, i in enumerate(keep) if any(isinstance(r[i], float) for r in table["rows"])]
            b.table([table["columns"][i] for i in keep], [[r[i] for i in keep] for r in table["rows"]], money_columns=numeric)
            if table["count"] > len(table["rows"]):
                b.text(f"The first {len(table['rows'])} of {table['count']} rows are shown.")
        if s.exceptions:
            b.text("Exceptions", bold=True)
            columns = [c for c in s.exceptions[0]["record"] if not c.startswith("_") and not c.endswith(": found")][:14]
            b.table([_heading(c, evidence) for c in columns] + ["Why"], [[e["record"].get(c) for c in columns] + [_reason(e)] for e in s.exceptions])
        elif s.kind != "figure" and working:
            b.text(f"{s.tested} rows tested. " + ("None fails." if s.status == Status.VERIFIED else "No failure is confirmed."))
    path.parent.mkdir(parents=True, exist_ok=True)
    b.save(str(path))
    return path
