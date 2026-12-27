"""The GenesisAI agent team on statements it has never seen: generated with varied layouts, wording and frameworks,
with known movements and planted errors, so the expected answers are known without hardcoding any client."""

from __future__ import annotations

import random
import sqlite3
from pathlib import Path

import pytest
from openpyxl import Workbook, load_workbook

from audit_agent.genesis import fs_intel, orchestrator
from audit_agent.genesis.contracts import AgentResult, Status, TaskContract
from audit_agent.genesis.engine import Engine, History
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, Policy, Provider
from audit_agent.workpapers.readers import Inputs

LAYOUTS = [
    # (framework words, BS caption, P&L caption, currency line, label style)
    ("Ind AS", "Balance Sheet as at March 31, 2026", "Statement of Profit and Loss for the year ended March 31, 2026",
     "(All amounts in ₹ lakhs unless otherwise stated) prepared under Ind AS, Schedule III", "Ind AS"),
    ("IFRS", "Statement of financial position as at 31 December 2025", "Statement of comprehensive income for the year ended 31 December 2025",
     "(Amounts in USD thousands) prepared under IFRS", "IFRS"),
    ("NFRS", "Statement of Financial Position as at Ashadh end (16 July 2025)", "Statement of Profit or Loss for the year ended 16 July 2025",
     "(Amount in NPR) prepared in accordance with NFRS", "NFRS"),
]


def make_fs(folder: Path, layout: int, seed: int, cast_error: bool = False, note_error: bool = False) -> dict:
    rnd = random.Random(seed)
    fw, bs_cap, pl_cap, unit, _ = LAYOUTS[layout]
    cy_year, py_year = ("2026", "2025") if layout == 0 else ("2025", "2024")
    heads = {0: (f"As at March 31, {cy_year}", f"As at March 31, {py_year}"),
             1: (f"31 December {cy_year}", f"31 December {py_year}"),
             2: (f"FY {int(cy_year) - 1}-{cy_year[2:]}", f"FY {int(py_year) - 1}-{py_year[2:]}")}[layout]
    ppe_py, rec_py, cash_py = rnd.randint(500, 900), rnd.randint(300, 600), rnd.randint(100, 300)
    ppe_cy, rec_cy, cash_cy = ppe_py + rnd.randint(-20, 20), rec_py * 2, cash_py + 1  # receivables double
    eq_py, eq_cy = ppe_py + rec_py + cash_py - 200, ppe_cy + rec_cy + cash_cy - 260
    pay_py, pay_cy = 200, 260
    rec_parts_cy, rec_parts_py = (rec_cy - 40, 40), (rec_py - 35, 35)
    wb = Workbook()
    bs = wb.active
    bs.title = "BS"
    bs.append(["Sample Client Limited"]); bs.append([bs_cap]); bs.append([unit]); bs.append([])
    bs.append(["Particulars", "Note", heads[0], heads[1]])
    rows = [("ASSETS", None, None, None), ("Non-current assets", None, None, None),
            ("Property, plant and equipment", "3", ppe_cy, ppe_py),
            ("Current assets", None, None, None),
            ("Trade receivables", "4", rec_cy, rec_py), ("Cash and cash equivalents", "5", cash_cy, cash_py),
            ("Total assets", None, ppe_cy + rec_cy + cash_cy + (7 if cast_error else 0), ppe_py + rec_py + cash_py),
            ("EQUITY AND LIABILITIES", None, None, None), ("Equity", None, eq_cy, eq_py),
            ("Current liabilities", None, None, None), ("Trade payables", "6", pay_cy, pay_py),
            ("Total equity and liabilities", None, eq_cy + pay_cy, eq_py + pay_py)]
    for r in rows:
        bs.append(list(r))
    pl = wb.create_sheet("PL")
    rev_py = rnd.randint(3000, 5000)
    rev_cy = int(rev_py * 1.05)
    exp_py, exp_cy = int(rev_py * 0.8), int(rev_py * 0.8) + 400  # expenses jump
    pl.append(["Sample Client Limited"]); pl.append([pl_cap]); pl.append([unit]); pl.append([])
    pl.append(["Particulars", "Note", heads[0].replace("As at", "Year ended"), heads[1].replace("As at", "Year ended")])
    for r in [("Revenue from operations", "7", rev_cy, rev_py), ("Other expenses", "8", exp_cy, exp_py),
              ("Profit before tax", None, rev_cy - exp_cy, rev_py - exp_py),
              ("Profit for the year", None, rev_cy - exp_cy, rev_py - exp_py)]:
        pl.append(list(r))
    notes = wb.create_sheet("Note 4 Receivables")
    notes.append(["Note 4 Trade receivables"]); notes.append(["Particulars", heads[0], heads[1]])
    notes.append(["Unsecured, considered good", rec_parts_cy[0] + (5 if note_error else 0), rec_parts_py[0]])
    notes.append(["Credit impaired", rec_parts_cy[1], rec_parts_py[1]])
    notes.append(["Total", rec_cy + (5 if note_error else 0), rec_py])
    path = folder / f"fs_{layout}_{seed}.xlsx"
    wb.save(path)
    return {"path": path, "framework": fw, "rec": (rec_cy, rec_py), "cast_error": cast_error}


@pytest.mark.parametrize("layout", [0, 1, 2])
def test_understands_unfamiliar_statements(tmp_path, layout):
    case = make_fs(tmp_path, layout, seed=layout + 11)
    data = Inputs(tmp_path)
    u = fs_intel.understand(data)
    kinds = {p["kind"] for p in u["primary"]}
    assert {"balance_sheet", "profit_and_loss"} <= kinds
    assert u["framework"]["framework"] == case["framework"]
    assert u["entity"] == "Sample Client Limited"


@pytest.mark.parametrize("layout", [0, 1, 2])
def test_full_run_verified_with_formulas_and_sources(tmp_path, layout):
    src = tmp_path / "in"
    src.mkdir()
    case = make_fs(src, layout, seed=layout + 21)
    out = orchestrator.run("Perform detailed variance analysis of the balance sheet and P&L and investigate significant "
                           "movements", [case["path"]], engagement_id="E1", home=tmp_path / "home",
                           out_path=tmp_path / "wp.xlsx")
    # the arithmetic is verified; movements with no note behind them leave the investigation partly open
    assert out.status == "partially_completed", out.summary
    review = next(r for r in out.results.values() if r["agent"] == "quality_review")
    assert review["status"] == "verified" and not review["output"]["problems"]
    assert review["output"]["checks"]["figure equals source"] >= 20
    assert any("investigation" in o for o in review["output"]["open"])
    var = next(r for r in out.results.values() if r["agent"] == "variance")
    sig = {r["label"] for t in var["output"]["tables"] for r in t["rows"] if r["significant"]}
    assert "Trade receivables" in sig and "Other expenses" in sig
    inv = next(r for r in out.results.values() if r["agent"] == "investigation")
    rec = next(c for c in inv["output"]["cases"] if c["line"] == "Trade receivables")
    assert rec["drivers"]["found"] and rec["drivers"]["adds_up"]
    wb = load_workbook(tmp_path / "wp.xlsx")
    ws = wb["BS variance"]
    assert any(str(ws[f"F{n}"].value).startswith("=N(D") for n in range(5, 20))
    assert any("!" in str(ws[f"L{n}"].value or "") for n in range(5, 20))
    assert "verified" in str(wb["Summary"].cell(1, 1).value) or any(
        "verified" in str(c.value or "") for row in wb["Summary"].iter_rows() for c in row)
    assert case["path"].exists()  # the original evidence is untouched


def test_planted_casting_and_note_errors_are_raised(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    case = make_fs(src, 0, seed=5, cast_error=True, note_error=True)
    out = orchestrator.run("Analyse the financial statements and identify abnormalities", [case["path"]],
                           engagement_id="E2", home=tmp_path / "home", out_path=tmp_path / "wp.xlsx")
    fs = next(r for r in out.results.values() if r["agent"] == "financial_statements")
    titles = " | ".join(f["title"] for f in fs["findings"])
    assert "Total does not add up: Total assets" in titles
    assert "Face and note differ: Trade receivables" in titles or any(
        l["line"] == "Trade receivables" and l["status"] != "traced" for l in fs["output"]["note_links"])


def test_reviewer_catches_a_tampered_figure(tmp_path):
    from audit_agent.genesis import quality, workpaper
    src = tmp_path / "in"
    src.mkdir()
    case = make_fs(src, 1, seed=8)
    original = workpaper.write

    def tampered(path, context, results, request):
        layout = original(path, context, results, request)
        wb = load_workbook(path)
        ws = wb["BS variance"]
        row = layout["variance_sheets"]["BS variance"]["rows"][1]["row"]
        ws[f"D{row}"] = (ws[f"D{row}"].value or 0) + 1000
        wb.save(path)
        return layout

    workpaper.write = tampered
    try:
        out = orchestrator.run("variance analysis of the balance sheet", [case["path"]], engagement_id="E3",
                               home=tmp_path / "h", out_path=tmp_path / "wp.xlsx")
    finally:
        workpaper.write = original
    review = next(r for r in out.results.values() if r["agent"] == "quality_review")
    assert review["status"] == "requires_review"
    assert any("holds" in p for p in review["output"]["problems"])


def test_history_is_kept_per_engagement(tmp_path):
    src = tmp_path / "in"
    src.mkdir()
    case = make_fs(src, 0, seed=3)
    home = tmp_path / "home"
    a = orchestrator.run("variance analysis of the P&L", [case["path"]], engagement_id="A", home=home, out_path=tmp_path / "a.xlsx")
    orchestrator.run("variance analysis of the P&L", [case["path"]], engagement_id="B", home=home, out_path=tmp_path / "b.xlsx")
    history = History(home / "genesis.sqlite3")
    assert [r["run_id"] for r in history.runs("A")] == [a.run_id]
    assert history.tasks(a.run_id, "B") == []
    assert history.tasks(a.run_id, "A")


# ------------------------------------------------------------------------------------------- engine
class _Echo:
    def __init__(self, name, fail=False):
        self.name, self.fail = name, fail

    def run(self, contract, context):
        if self.fail:
            raise RuntimeError("boom")
        return AgentResult(contract.task_id, self.name, Status.COMPLETED, "ok")


def test_engine_blocks_dependents_of_a_failed_task():
    a, b = TaskContract("bad", "x", retries=1), TaskContract("good", "y")
    c = TaskContract("good", "z", depends_on=[a.task_id])
    results = Engine({"bad": _Echo("bad", fail=True), "good": _Echo("good")}).run("r", [a, b, c], {})
    assert results[a.task_id].status == Status.UNRESOLVED
    assert results[b.task_id].status == Status.COMPLETED
    assert results[c.task_id].status == Status.BLOCKED


# ------------------------------------------------------------------------------------------ gateway
class _Fake(Provider):
    def __init__(self, name, local, reply="OK"):
        self.name, self.local, self.reply, self.calls = name, local, reply, 0

    def reachable(self):
        return True, ""

    def models(self):
        return [{"provider": self.name, "model": f"{self.name}-model", "size_gb": 0, "parameters": "7B", "local": self.local}]

    def chat(self, model, messages, *, timeout, json_mode, options):
        self.calls += 1
        return self.reply, {}


def test_external_provider_never_gets_client_evidence_without_approval(tmp_path):
    external = _Fake("cloud", local=False)
    gw = Gateway(tmp_path, providers=[external])
    with pytest.raises(GatewayError):
        gw.ask(Call("chat", [{"role": "user", "content": "client data"}], engagement_id="E1"))
    gw.policy = Policy(external_enabled={"cloud": True})
    with pytest.raises(GatewayError):  # zero-spend guard: not confirmed free
        gw.ask(Call("chat", [{"role": "user", "content": "x"}], confidential=False))
    gw.policy = Policy(external_enabled={"cloud": True}, free_tier_confirmed={"cloud": True})
    with pytest.raises(GatewayError):  # confidential, engagement not approved
        gw.ask(Call("chat", [{"role": "user", "content": "x"}], engagement_id="E1"))
    assert external.calls == 0
    gw.policy.approved_engagements = {"cloud": ["E1"]}
    assert gw.ask(Call("chat", [{"role": "user", "content": "x"}], engagement_id="E1")).text == "OK"


def test_local_first_and_structured_output_validated(tmp_path):
    local = _Fake("local", local=True, reply='```json\n{"answer": 1}\n```')
    gw = Gateway(tmp_path, providers=[local, _Fake("cloud", local=False)])
    reply = gw.ask(Call("extract", [{"role": "user", "content": "x"}], json_keys=("answer",)))
    assert reply.provider == "local" and reply.data == {"answer": 1}
    with pytest.raises(GatewayError):
        gw.ask(Call("extract", [{"role": "user", "content": "x"}], json_keys=("missing",), retries=0))
    log = (tmp_path / "model_usage.jsonl").read_text()
    assert "client" not in log and '"x"' not in log  # sizes and outcomes only, never the prompt


def test_no_model_is_reported_honestly(tmp_path):
    class Down(_Fake):
        def reachable(self):
            return False, "down"
    gw = Gateway(tmp_path, providers=[Down("local", local=True)])
    status = gw.status()
    assert status["reasoning_available"] is False and "still here" in status["message"]
    src = tmp_path / "in"
    src.mkdir()
    case = make_fs(src, 0, seed=9)
    out = orchestrator.run("variance analysis of the balance sheet", [case["path"]], engagement_id="E", home=tmp_path,
                           out_path=tmp_path / "wp.xlsx", use_model=True, gateway=gw)
    assert out.status in ("verified", "partially_completed") and out.narrative == ""  # deterministic work still done, no AI claim
