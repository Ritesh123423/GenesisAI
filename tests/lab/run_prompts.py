"""Route every message in tests/lab/prompts.py the way the chat would, and report where it went wrong.

Generator: tests/lab/prompts.py (labelled messages).  Checker: this file routes each message through the real
decision functions of EngagementAssistantService (no model, no server) and compares with the label.  Diagnoser:
for every wrong route it names the gate that decided it, so mismatches can be grouped by cause.

Run:  cd /Users/manishapaudel/Documents/audit-agent && timeout 200 nice -n 15 .venv/bin/python -m tests.lab.run_prompts [-v]
"""

from __future__ import annotations

import os
import re
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from types import SimpleNamespace

from audit_agent.agent import capabilities, orchestrator, task_router
from audit_agent.agent.engagement_assistant import EngagementAssistantService as S
from audit_agent.data import planner as data_planner
from audit_agent.workpapers import maker

from tests.lab.prompts import ALL, Case

os.environ["GENESIS_PLANNER"] = "0"  # this lab measures the routes the program finds without the model
maker.available = lambda: None  # never load a model; "available" means the router may choose it

FILES = {
    "PREPAID_EXPENSES_FY_2025-26.xlsx": {"Prepaid": ["Particulars", "Date of Payment", "Amount", "Period From", "Period To", "Prepaid Amount"],
                                         "Summary": ["Head", "Amount"]},
    "TR_AS_ON_31ST_MAR_2026.xlsx": {"TR Ageing": ["Party Name", "0-90", "91-180", "181-365", ">365", "Total"],
                                    "Notes": ["Note"]},
    "Debtors_Ageing.xlsx": {"Sheet1": ["Customer", "Invoice No", "Invoice Date", "Amount", "Days"],
                            "Confirmation": ["Customer", "Balance as per books", "Balance as per confirmation"]},
}

# What an actual route may be and still count as right, for each expected route.
ACCEPT = {
    "workpaper": {"workpaper"},
    "bank_rec": {"bank_rec"},
    "chat": {"chat"} | {f"engine:{x}" for x in ("total", "count", "top_n", "average", "group", "summary", "filter", "trend",
                                                "anomalies", "missing", "yoy", "budget_variance", "profile", "unusual_months")},
    "direct": {"direct"},
    "report": {"report"},
}


def make_files() -> Path:
    import openpyxl
    folder = Path(tempfile.mkdtemp(prefix="genesis_prompts_"))
    for name, sheets in FILES.items():
        book = openpyxl.Workbook()
        book.remove(book.active)
        for title, heads in sheets.items():
            ws = book.create_sheet(title)
            ws.append(heads)
            for i in range(1, 6):
                ws.append([f"Row {i}"] + [1000 * i] * (len(heads) - 1))
        book.save(folder / name)
    return folder


def stub(folder: Path, prev: bool) -> SimpleNamespace:
    inv = [{"id": f"e{i}", "file": name, "filename": name} for i, name in enumerate(FILES)]
    events = [{"event": "tool_start", "data": {"tool": "make_workpaper"}}] if prev else []
    return SimpleNamespace(inventory=inv, task_mode="general", turn_evidence_ids=[r["id"] for r in inv], workspace=folder,
                           session={"events": events}, plan=None)


# --------------------------------------------------------------------------- the diagnoser: which gate decided

E = "audit_agent/agent/engagement_assistant.py"
_SOURCE = (Path(__file__).resolve().parents[2] / E).read_text().splitlines()


def ln(needle: str) -> str:
    """file:line of the first source line containing ``needle``, read now so the report follows edits to the file."""
    for number, text in enumerate(_SOURCE, 1):
        if needle in text:
            return f"{E}:{number}"
    return f"{E}:?"


def why_not_work_on_data(svc: S, prepared, prompt: str) -> str:
    """Mirror of _asks_for_work_on_data, naming the condition that said no (or yes)."""
    words = " ".join(task_router.split_prompt(prompt)[0].split())
    if not words:
        return "empty"
    if svc._QUESTION.search(words):
        return f"{ln('_QUESTION = re.compile')} _QUESTION matched '{svc._QUESTION.search(words).group(0).strip()}'"
    if words.rstrip().endswith("?") and not svc._DELIVER.search(words):
        return f"{ln('words.rstrip().endswith')} ends with '?' and no _DELIVER verb"
    named_area = bool(svc._AUDIT_AREAS.search(words))
    named_file = bool(set(re.findall(r"[a-z]{2,}", words.casefold())) - svc._PLAIN_NAME_WORDS & svc._data_words(prepared))
    deliver = bool(svc._DELIVER.search(words))
    if (named_area or named_file) and deliver:
        return "yes:named+deliver"
    if svc._FAULTS.search(words) and svc._DATA_NOUNS.search(words):
        return "yes:faults+data_noun"
    if svc._previous_workpaper(prepared) and svc._FOLLOW_UP.search(words):
        return "yes:follow_up"
    parts = []
    if not (named_area or named_file):
        parts.append("no _AUDIT_AREAS word and no file/sheet-name word")
    if not deliver:
        parts.append("no _DELIVER verb")
    if svc._previous_workpaper(prepared) and not svc._FOLLOW_UP.search(words):
        parts.append("prev workpaper but _FOLLOW_UP did not match")
    if not svc._previous_workpaper(prepared):
        parts.append("no previous workpaper")
    return f"{ln('def _asks_for_work_on_data')} " + "; ".join(parts)


def trace_workpaper(svc: S, prepared, prompt: str) -> tuple[bool, str]:
    """Why the workpaper was or was not chosen: the request reader's view of the message."""
    r = svc._reading(prepared, prompt)
    return svc._wants_model_workpaper(prepared, prompt), (
        f"reader: kind={r.kind} area={r.names_area} data={r.names_data} verb={r.has_verb} faults={r.faults} "
        f"bank={r.bank} formats_only={r.formats_only} text='{r.text}'")


def route(svc: S, prepared, prompt: str) -> tuple[str, str]:
    """The route _dispatch_turn would take (engagement_assistant.py:874), and the gate that chose it."""
    words = " ".join(task_router.split_prompt(prompt)[0].split())
    if words and (svc._HELP.match(words) or svc._reading(prepared, prompt).kind == "acknowledge"):
        return "direct", "acknowledgement or help"
    real, gate = trace_workpaper(svc, prepared, prompt)
    if svc._wants_team_analysis(prepared, prompt):
        # the agent team takes statement analysis first, and hands it to the workpaper maker when the files hold
        # no statements, so for routing it is the workpaper route
        return "workpaper", "agent team (falls back to the workpaper maker) | " + gate
    if svc._wants_assignment(prepared, prompt):
        return "assignment", "planned as an assignment | " + gate
    if real:
        return "workpaper", gate
    r = svc._reading(prepared, prompt)
    if r.kind == "work" and r.bank and re.search(r"\bbank\s+reconciliation\b", r.text):
        return "bank_rec", gate
    plan = task_router.plan(prompt, "auto", has_evidence=True)
    if plan.action == "unsupported_task":
        return "unsupported", f"{gate} -> task_router.plan unsupported_task '{plan.unsupported}' (capabilities.py UNSUPPORTED_TASKS)"
    if plan.action == "clarify":
        return "clarify", f"{gate} -> task_router.plan clarify ({plan.reason_code})"
    if svc._is_explicit_bank_reconciliation(prompt) or plan.action == "reconcile":
        return "bank_rec", gate
    cap = capabilities.get(plan.action)
    if cap is not None and cap.result == "finance":
        return f"engine:{plan.action}", gate
    if orchestrator.decompose(plan.prompt):
        return "engine:orchestrated", f"{gate} -> orchestrator.decompose"
    if plan.action == "export_unsupported":
        return "unsupported", f"{gate} -> export_unsupported"
    if cap is not None:
        return f"engine:{plan.action}", gate
    if plan.action == "generate":
        outs = plan.outputs or ["xlsx"]
        if any(o in ("docx", "pdf", "pptx", "md", "txt") for o in outs):
            return "report", f"{gate} -> task_router.plan generate {outs}"
        return "engine:generate", f"{gate} -> task_router.plan generate {outs} (old data workpaper / ask)"
    intent = data_planner.detect_intent(plan.prompt)
    if plan.action in S.DATA_ACTIONS and intent is not None:
        return f"engine:{intent}", gate
    return "chat", gate


# --------------------------------------------------------------------------- the checker

def main(verbose: bool = False) -> int:
    folder = make_files()
    svc = S.__new__(S)
    by_route: dict[str, Counter] = defaultdict(Counter)
    by_tag: dict[str, Counter] = defaultdict(Counter)
    wrong: list[tuple[Case, str, str]] = []
    for case in ALL:
        prepared = stub(folder, case.prev)
        actual, gate = route(svc, prepared, case.text)
        ok = actual in ACCEPT[case.route]
        by_route[case.route]["ok" if ok else "bad"] += 1
        by_tag[case.tag]["ok" if ok else "bad"] += 1
        if not ok:
            wrong.append((case, actual, gate))
        elif verbose:
            print(f"  ok  [{case.route}] {case.text!r} -> {actual}")

    def line(name: str, c: Counter) -> str:
        total = c["ok"] + c["bad"]
        return f"  {name:<12} {c['ok']:>4}/{total:<4} {100 * c['ok'] / total:5.1f}%"

    print(f"\n{len(ALL)} messages\n\nAccuracy by expected route:")
    for name in sorted(by_route):
        print(line(name, by_route[name]))
    print("\nAccuracy by wording:")
    for name in sorted(by_tag):
        print(line(name, by_tag[name]))
    total_ok = sum(c["ok"] for c in by_route.values())
    print(f"\n  overall      {total_ok}/{len(ALL)} {100 * total_ok / len(ALL):.1f}%")

    print(f"\nMismatches ({len(wrong)}), grouped by deciding gate:")
    groups: dict[str, list] = defaultdict(list)
    for case, actual, gate in wrong:
        key = re.sub(r"'[^']*'", "'…'", gate) if "_QUESTION matched" in gate else gate
        groups[key].append((case, actual))
    for key, rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        print(f"\n  [{len(rows)}] {key}")
        for case, actual in rows:
            print(f"      expected {case.route:<9} got {actual:<20} {'prev ' if case.prev else ''}{case.text!r}")
    return 0 if not wrong else 1


if __name__ == "__main__":
    sys.exit(main("-v" in sys.argv))
