"""The test lab: three agents that try GenesisAI on many client files and requests, and report what goes wrong.

- The generator agent takes each synthetic client file (tests/client_files.py, errors planted on purpose) and makes
  variants the way real clients' files differ: other headings, columns in another order, numbers written as text
  with Indian grouping or Dr/Cr, dates as text, more title rows, headings split over two rows, the table moved
  across or onto a later sheet, no total line, blank rows and columns, CSV instead of Excel. It also writes many
  ways of asking for the work.
- The checker agent runs each variant through GenesisAI exactly as the chat would (routing, reading, the audit
  team's procedures) and checks every planted error is still reported, nothing new is raised, and the request goes
  to the workpaper.
- The diagnoser agent compares a failing variant with its unchanged original, finds the stage where they part
  (reading, headings, rows, which agent took the listing, a relation, a finding) and names the change that caused it.

Run:  .venv/bin/python -m tests.lab.lab [cases-per-area] [seed]
Nothing here calls a language model, so it is fast and does not load the Mac.
"""

from __future__ import annotations

import csv
import datetime as dt
import random
import re
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from client_files import ALL  # noqa: E402

from audit_agent.workpapers.readers import inputs  # noqa: E402

# What an auditor must find in each area (patterns over the findings), whatever the file looks like.
MUST_FIND = {
    "fixed assets": [r"Asset 7\b", r"Asset 19\b"],
    "inventory": [r"Item 11\b", r"Item 23\b", r"Item 5\b"],
    "sales register": [r"INV/30", r"more than once", r"GST.*is not|is not.*GST"],
    "payroll": [r"Employee 9\b", r"Employee 14\b"],
    "trial balance": [r"12,345"],
    "bank": [r"Party 12\b", r"Party 35\b", r"590|[Bb]ank charges"],
    "trade payables": [r"Vendor 4\b", r"Vendor 20\b"],
    "borrowings": [r"Loan 3\b"],
}

AREA_WORDS = {
    "fixed assets": ["fixed assets", "PPE", "fixed asset register", "property plant and equipment"],
    "inventory": ["inventory", "stock", "closing stock", "stock register"],
    "sales register": ["sales", "revenue", "sales register", "turnover"],
    "payroll": ["payroll", "salaries", "salary register", "employee benefits"],
    "trial balance": ["trial balance", "TB"],
    "bank": ["bank", "cash book", "bank book", "bank balance"],
    "trade payables": ["trade payables", "creditors", "payables ageing", "sundry creditors"],
    "borrowings": ["loans", "borrowings", "loan schedule", "interest on loans"],
}
ASKS = [
    "make workpaper for {a}", "prepare the {a} workpaper and find discrepancies", "give me {a} working",
    "audit {a}", "check the {a} and find errors", "{a} workpaper please", "can you prepare a workpaper for {a}",
    "find mistakes in the {a} file", "vouch and test {a}", "do the {a} audit work", "analyse {a}",
    "please make proper working paper of {a} with all checks", "give me again for {a}", "{a} lead schedule",
    "verify {a} and report exceptions",
]
QUESTIONS = ["what is the total of {a}?", "how much is {a}?", "which file has {a}?", "thanks", "ok great"]


# --------------------------------------------------------------------------- the generator agent

SYNONYMS = [
    (r"^asset code$", ["Asset No.", "Code", "Tag No"]), (r"^description$", ["Particulars", "Asset Name", "Details"]),
    (r"^opening", ["Op. Balance", "Gross Block as on 01.04.2025", "Opening Balance"]),
    (r"^additions?$", ["Add.", "Additions during the year", "Purchases"]),
    (r"^deletions?$", ["Disposals", "Ded.", "Sold/Discarded"]),
    (r"^closing", ["Cl. Balance", "Gross Block as on 31.03.2026", "Balance c/f"]),
    (r"^rate", ["Dep Rate", "Rate (%)", "WDV Rate"]), (r"^depreciation$", ["Dep for the year", "Depn.", "Depreciation charged"]),
    (r"qty|quantity", ["Qty.", "Quantity (Nos)", "Units"]), (r"^rate$", ["Unit Rate", "Rate/Unit", "Price"]),
    (r"^value$", ["Amount", "Stock Value", "Value (Rs)"]), (r"^date$", ["Dt.", "Txn Date", "Voucher Date"]),
    (r"^debit", ["Dr", "Debit (Rs)", "Dr. Amount"]), (r"^credit", ["Cr", "Credit (Rs)", "Cr. Amount"]),
    (r"^balance", ["Bal.", "Running Balance", "Closing Bal"]), (r"narration|particular", ["Remarks", "Description", "Details"]),
    (r"invoice", ["Bill No", "Inv. No.", "Document No"]), (r"taxable", ["Assessable Value", "Taxable Amt"]),
    (r"gst", ["Tax", "IGST/CGST+SGST", "GST Amt"]), (r"basic", ["Basic Pay", "Basic Salary"]), (r"gross", ["Gross Pay", "Total Earnings"]),
    (r"net", ["Net Pay", "Take Home"]), (r"vendor|party|name", ["Supplier", "Name of Party", "Creditor"]),
    (r"total", ["Total Outstanding", "Balance", "Amount Due"]), (r"interest", ["Interest Charged", "Int. for the year"]),
]


def _grid(path: Path) -> dict[str, list[list]]:
    from openpyxl import load_workbook
    book = load_workbook(path)
    return {ws.title: [list(r) for r in ws.iter_rows(values_only=True)] for ws in book.worksheets}


def _heading_row(rows: list[list]) -> int:
    for i, r in enumerate(rows):
        filled = [v for v in r if v not in (None, "")]
        if len(filled) >= 3 and all(isinstance(v, str) for v in filled):
            return i
    return 0


def _indian(x: float) -> str:
    neg, x = x < 0, abs(x)
    whole, frac = f"{x:.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:]); head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join(groups + [tail]) + "." + frac
    return ("-" if neg else "") + text


@dataclass
class Variant:
    area: str
    changes: list[str]
    sheets: dict[str, list[list]]
    csv: bool = False


def _perturb(rows: list[list], change: str, rnd: random.Random) -> list[list]:
    h = _heading_row(rows)
    head, body = rows[:h + 1], rows[h + 1:]
    if change == "synonyms":
        new = []
        for v in head[-1]:
            name = v
            if isinstance(v, str):
                for pat, options in SYNONYMS:
                    if re.search(pat, v.strip(), re.I):
                        name = rnd.choice(options); break
            new.append(name)
        if len({str(x).casefold() for x in new if x}) == len([x for x in new if x]):
            head[-1] = new
    elif change == "upper":
        head[-1] = [v.upper() if isinstance(v, str) else v for v in head[-1]]
    elif change == "shuffle":
        order = list(range(len(head[-1])))
        rest = order[1:]
        rnd.shuffle(rest)
        order = [0] + rest
        head[-1] = [head[-1][i] if i < len(head[-1]) else None for i in order]
        body = [[(r[i] if i < len(r) else None) for i in order] for r in body]
    elif change == "text numbers":
        body = [[(_indian(v) if isinstance(v, float) or (isinstance(v, int) and not isinstance(v, bool) and abs(v) > 999) else v)
                 for v in r] for r in body]
    elif change == "text dates":
        fmt = rnd.choice(["%d/%m/%Y", "%d-%b-%y", "%d.%m.%Y"])
        body = [[(v.strftime(fmt) if isinstance(v, (dt.date, dt.datetime)) else v) for v in r] for r in body]
    elif change == "more titles":
        head = [["Prepared by: Accounts Dept"], ["Client: ACME LIMITED (Unit 2)"], ["Rs. in actuals"]] + head
    elif change == "no blank above headings":
        head = [r for r in head[:-1] if any(v not in (None, "") for v in r)] + [head[-1]]
    elif change == "split headings":
        top, bottom = [], []
        for v in head[-1]:
            if isinstance(v, str) and " " in v.strip():
                a, b = v.strip().split(" ", 1); top.append(a); bottom.append(b)
            else:
                top.append(None); bottom.append(v)
        head = head[:-1] + [top, bottom]
    elif change == "offset columns":
        head = [[None, None] + list(r) for r in head]
        body = [[None, None] + list(r) for r in body]
    elif change == "blank rows":
        out = []
        for i, r in enumerate(body):
            out.append(r)
            if i % 9 == 4:
                out.append([None] * len(r))
        body = out
    elif change == "no total":
        body = [r for r in body if not (r and isinstance(r[0], str) and r[0].strip().casefold().startswith("total"))]
    elif change == "blank column":
        at = rnd.randrange(1, max(2, len(head[-1])))
        head = [list(r[:at]) + [None] + list(r[at:]) for r in head]
        body = [list(r[:at]) + [None] + list(r[at:]) for r in body]
    elif change == "notes below":
        body = body + [[], ["Notes:"], ["1. Figures are subject to audit."], ["2. Prepared from the books of account."]]
    return head + body


CHANGES = ["synonyms", "upper", "shuffle", "text numbers", "text dates", "more titles", "no blank above headings",
           "split headings", "offset columns", "blank rows", "no total", "blank column", "notes below",
           "later sheet", "csv"]


def generate(per_area: int, seed: int) -> list[Variant]:
    rnd = random.Random(seed)
    out = []
    for area, build in ALL.items():
        book, _ = build()
        tmp = Path(tempfile.mkdtemp()) / "x.xlsx"
        book.save(tmp)
        original = _grid(tmp)
        out.append(Variant(area, [], original))
        singles = [[c] for c in CHANGES]
        combos = [rnd.sample(CHANGES, rnd.choice([2, 3])) for _ in range(per_area)]
        for changes in singles + combos:
            sheets = {k: [list(r) for r in v] for k, v in original.items()}
            names = list(sheets)
            for c in changes:
                if c in ("later sheet", "csv"):
                    continue
                for name in names:
                    sheets[name] = _perturb(sheets[name], c, rnd)
            if "later sheet" in changes:
                sheets = {"Notes": [["Working notes"], ["See next sheet"]], **sheets}
            out.append(Variant(area, changes, sheets, csv="csv" in changes and len(sheets) == 1))
    return out


def _write(v: Variant, folder: Path) -> None:
    if v.csv:
        name, rows = next(iter(v.sheets.items()))
        with open(folder / f"{name}.csv", "w", newline="") as f:
            csv.writer(f).writerows([["" if c is None else (c.isoformat() if isinstance(c, (dt.date, dt.datetime)) else c)
                                      for c in r] for r in rows])
        return
    from openpyxl import Workbook
    book = Workbook(); book.remove(book.active)
    for name, rows in v.sheets.items():
        ws = book.create_sheet(name[:31])
        for r in rows:
            ws.append(list(r))
    book.save(folder / "client.xlsx")


# --------------------------------------------------------------------------- the checker agent

@dataclass
class Result:
    variant: Variant
    found: list
    text: str
    missed: list[str] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)
    data: object = None
    error: str = ""


def run(v: Variant) -> Result:
    folder = Path(tempfile.mkdtemp())
    _write(v, folder)
    try:
        data = inputs(folder)
        found = data.procedures()
    except Exception as e:  # noqa: BLE001
        return Result(v, [], "", list(MUST_FIND[v.area]), [], None, f"{type(e).__name__}: {e}")
    text = "\n".join(f for p in found for f in p.findings)
    missed = [p for p in MUST_FIND[v.area] if not re.search(p, text, re.I)]
    return Result(v, found, text, missed, [], data)


_KINDS = re.compile(r"is not|negative|more than once|missing from the series|unexplained|more than a year|other side|"
                    r"do not agree|differ|outside the period|no narration|after the period|expired|ended|whole months|"
                    r"neither basis|monthly", re.I)


def _key(finding: str) -> tuple:
    """A finding by its kind and the rows it names, so the same matter under other headings compares equal."""
    kind = tuple(sorted({m.casefold() for m in _KINDS.findall(finding)}))
    rows = tuple(sorted(set(re.findall(r"\b[A-Z][a-z]+ \d+\b", finding))))
    return kind, rows


def routing(cases: int, seed: int) -> list[tuple[str, bool, bool]]:
    """Each way of asking goes where it should: requests for work to the workpaper, questions to the chat."""
    from audit_agent.agent.engagement_assistant import EngagementAssistantService
    from audit_agent.workpapers import maker
    maker.available = lambda: None
    svc = EngagementAssistantService.__new__(EngagementAssistantService)
    rnd = random.Random(seed)
    folder = Path(tempfile.mkdtemp())
    out = []
    for area, build in ALL.items():
        book, _ = build()
        name = f"{area.replace(' ', '_')}_FY_2025-26.xlsx"
        book.save(folder / name)
        inv = [{"id": "a", "file": name, "filename": name}]
        for prev in (False, True):
            events = [{"event": "tool_start", "data": {"tool": "make_workpaper"}}] if prev else []
            turn = SimpleNamespace(inventory=inv, turn_evidence_ids=["a"], workspace=folder, session={"events": events}, plan=None)
            for ask in rnd.sample(ASKS, min(cases, len(ASKS))):
                prompt = ask.format(a=rnd.choice(AREA_WORDS[area]))
                out.append((prompt, True, svc._wants_model_workpaper(turn, prompt)))
            for ask in ("give me again for {a}", "make workpaper for {a}"):
                prompt = ask.format(a="bank reconciliation")
                out.append((prompt, False, svc._wants_model_workpaper(turn, prompt)))  # the bank engine's own work
            for q in QUESTIONS:
                prompt = q.format(a=rnd.choice(AREA_WORDS[area]))
                out.append((prompt, False, svc._wants_model_workpaper(turn, prompt)))
    return out


# --------------------------------------------------------------------------- the diagnoser agent

def diagnose(r: Result, base: Result) -> str:
    """Where a failing variant parts from its original, and so what in GenesisAI needs to be made general."""
    if r.error:
        return f"crashed while reading: {r.error}"
    d, b = r.data, base.data
    if not d.tables:
        return "no listing was read" + (f" (read as statement: {[s.name for s in d.statements]})" if d.statements else "")
    if d.statements and not b.statements:
        return f"a listing was read as a financial statement: {[s.name for s in d.statements]}"
    bt = {t.name: t for t in b.tables}
    for t in d.tables:
        o = bt.get(t.name) or (b.tables[0] if len(b.tables) == 1 else None)
        if o is None:
            continue
        if len(t.columns) < len(o.columns):
            return f"{t.name}: headings lost ({len(t.columns)} of {len(o.columns)}): read {t.columns}"
        if len(t.records) < len(o.records) * 0.9:
            return f"{t.name}: rows lost ({len(t.records)} of {len(o.records)})"
        nums = lambda tab: sum(1 for c in tab.columns for x in [tab.values(c)] if len(x) >= len(tab.records) * 0.5)
        if nums(t) < nums(o):
            return f"{t.name}: amount columns not read as numbers ({nums(t)} of {nums(o)})"
    bk = Counter((p.agent, p.kind) for p in base.found)
    rk = Counter((p.agent, p.kind) for p in r.found)
    if bk != rk:
        return f"a different agent took the listing: {dict(rk)} instead of {dict(bk)}"
    btitles = {row[0] for p in base.found for row in p.rows if p.kind == "consistency" and row}
    rtitles = {row[0] for p in r.found for row in p.rows if p.kind == "consistency" and row}
    lost = btitles - rtitles
    if lost:
        return f"checks lost: {sorted(lost)[:4]}"
    return "the finding was not reported although reading and agents agree"


def false_alarms(r: Result, base: Result) -> list[str]:
    known = {_key(f) for p in base.found for f in p.findings}
    return [f for p in r.found for f in p.findings if _key(f) not in known]


def main(per_area: int = 6, seed: int = 7) -> int:
    variants = generate(per_area, seed)
    results = [run(v) for v in variants]
    base = {r.variant.area: r for r in results if not r.variant.changes}
    failures, alarms = [], []
    by_change = defaultdict(lambda: [0, 0])
    for r in results:
        b = base[r.variant.area]
        r.extra = false_alarms(r, b) if r.data is not None and r.variant.changes else []
        ok = not r.missed and not r.error
        for c in r.variant.changes:
            by_change[c][0] += 1
            by_change[c][1] += 0 if ok else 1
        if not ok:
            failures.append((r, diagnose(r, b)))
        if r.extra:
            alarms.append(r)
    routes = routing(8, seed)
    wrong = [(p, want, got) for p, want, got in routes if want != got]

    print(f"GENERATOR: {len(variants)} client files over {len(ALL)} areas; {len(routes)} requests")
    print(f"CHECKER: {len(results) - len(failures)}/{len(results)} files had every planted error reported; "
          f"{len(alarms)} raised something new; {len(routes) - len(wrong)}/{len(routes)} requests routed right")
    print("\nFAILURE RATE BY CHANGE:")
    for c, (n, bad) in sorted(by_change.items(), key=lambda x: -x[1][1] / max(1, x[1][0])):
        print(f"  {c:26s} {bad}/{n}")
    print("\nDIAGNOSER:")
    grouped = defaultdict(list)
    for r, why in failures:
        grouped[re.sub(r"\d+", "#", why)[:110]].append(r)
    for why, rs in sorted(grouped.items(), key=lambda x: -len(x[1])):
        ex = rs[0]
        print(f"- {len(rs)}x {why}\n    e.g. {ex.variant.area} with {ex.variant.changes}; missed {ex.missed}")
    if alarms:
        print("\nNEW MATTERS RAISED (possible false alarms):")
        seen = Counter()
        for r in alarms:
            for f in r.extra[:3]:
                k = (r.variant.area, _key(f))  # one line per matter
                if seen[k]:
                    continue
                seen[k] += 1
                print(f"- {r.variant.area} {r.variant.changes}: {f[:160]}")
    if wrong:
        print("\nROUTING WRONG:")
        for p, want, got in wrong:
            print(f"- {'workpaper' if want else 'chat'} expected, got {'workpaper' if got else 'chat'}: {p}")
    return 1 if failures or wrong else 0


if __name__ == "__main__":
    sys.exit(main(*(int(a) for a in sys.argv[1:3])))
