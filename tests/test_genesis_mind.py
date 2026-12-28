"""The central intelligence without a model: what it reads, what it refuses, and what it takes as confirmed."""

from __future__ import annotations

import datetime as dt
import random
from pathlib import Path
from typing import Any

import pandas as pd
import pytest
from openpyxl import Workbook

from audit_agent.genesis import deliver, knowledge
from audit_agent.genesis import mind as m
from audit_agent.genesis.contracts import Status
from audit_agent.genesis.evidence import Evidence, binding, idkey, period_covered, plain_numbers
from audit_agent.genesis.gateway import Reply
from audit_agent.workpapers import maker
from tests.blind.files import docx


@pytest.fixture
def folder(tmp_path: Path) -> Path:
    return write_files(tmp_path)


def write_files(tmp_path: Path) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "Trips"
    for row in [["Hill Transport"], ["Trip sheet"], [], ["Trip No", "Driver", "Truck", "Trip Date", "Km", "Diesel (L)"]]:
        ws.append(row)
    for i in range(12):
        ws.append([f"TR-{i + 1:02d}", f"Driver {'ABC'[i % 3]}", f"mh 12 ab {100 + i % 4}", dt.date(2025, 5, 1 + i), 200 + 10 * i, 50 + 2.5 * i])
    ws.append(["Total", None, None, None, sum(200 + 10 * i for i in range(12)), sum(50 + 2.5 * i for i in range(12))])
    secret = wb.create_sheet("Rates")
    secret.sheet_state = "hidden"
    for row in [["Truck", "Standard km per litre"], ["MH-12-AB-100", 4], ["MH-12-AB-101", 4.5], ["MH-12-AB-102", 4], ["MH-12-AB-109", 5]]:
        secret.append(row)
    wb.save(tmp_path / "trips.xlsx")
    docx(tmp_path / "Fuel policy.docx", ["# Fuel policy", "Fuel use may exceed the standard by not more than 5%.",
                                         "Trips above 300 km must have a second driver."])
    return tmp_path


def test_evidence_reads_tables_rules_hidden_sheets_and_links(folder: Path) -> None:
    e = Evidence(folder)
    trips = next(f for f in e.frames.values() if "Trip No" in f.df)
    assert len(trips.df) == 12 and trips.totals, "the total row is kept apart from the records"
    assert trips.kinds["Trip Date"] == "date" and trips.kinds["Km"] == "number"
    assert trips.df["_row"].iloc[0] == 5
    rates = next(f for f in e.frames.values() if f.hidden)
    assert "Standard km per litre" in rates.df
    link = next(x for x in e.links if {x.left_on, x.right_on} == {"Truck"})
    assert link.common == 3 and link.respelt and [idkey(v) for v in link.only_left + link.only_right].count("mh12ab109") == 1
    assert any("not more than 5%" in r.text and "Fuel policy.docx" in r.source for r in e.rules)
    assert [r.text for r in e.rules if binding(r)] == ["Fuel use may exceed the standard by not more than 5%.",
                                                       "Trips above 300 km must have a second driver."]


def test_numbers_must_come_from_the_evidence() -> None:
    known = m.known_numbers("up to Rs 20,00,000, 8% thereafter, 5 lakh in all, twice the rate for 26 days")
    assert {2e6, 0.08, 1.08, 0.92, 5e5, 2.0, 26.0} <= known
    tables = {"t": pd.DataFrame({"Status": ["Active", "Disabled"], "x": [1.0, 2.0]})}
    assert not m.check_program('b = t[t["x"] * 1.08 > 2000000]', tables, known)
    assert "777" in m.check_program('b = t[t["x"] > 777]', tables, known)[0]


def test_lakh_grouping_is_shown_as_a_plain_number() -> None:
    assert plain_numbers("8% on the first Rs 20,00,000, then 1.5 crore in 2025-26; 26 days") == \
        "8% on the first Rs 20,00,000 [2000000], then 1.5 crore [15000000] in 2025-26; 26 days"
    tables = {"t": pd.DataFrame({"x": [1.0]})}
    assert "The evidence says 2000000" in m.check_program('t["x"] > 200000', tables, m.known_numbers("the first Rs 20,00,000"))[0]


def test_values_that_never_occur_and_other_imports_are_sent_back() -> None:
    tables = {"t": pd.DataFrame({"Status": ["Active", "Disabled"]})}
    assert "Active, Disabled" in m.check_program('t[t["Status"] == "active user"]', tables, set())[0]
    assert "Active, Disabled" in m.check_program('t[t["Status"].isin(["Resigned"])]', tables, set())[0]
    assert m.check_program("import socket", tables, set())
    assert "not valid Python" in m.check_program("t[", tables, set())[0]


def _result(items: list[str] = (), answers: list[tuple[str, float]] = ()) -> dict:
    return {"tested": [20], "limitations": [], "schedules": [], "each": [], "answers": [{"label": a, "value": v, "unit": ""} for a, v in answers],
            "flags": [{"item": i, "why": "x", "amount": None, "record": {"No": i, "_row": 4}} for i in items]}


def _step(kind: str, *results: dict | None, figures: list[str] = (), **more: Any) -> m.Step:
    s = m.Step("S", kind, "q", figures=list(figures), **more)
    s.workings = [{"by": str(n), "code": "", "result": r, "attempts": 1, "problem": "" if r else "failed"} for n, r in enumerate(results)]
    m.settle(s)
    return s


def test_only_what_two_workings_find_is_a_finding() -> None:
    s = _step("test", _result(["A-1", "A-2"]), _result(["a 1"]), _result(["A1", "A-9"]))
    assert [e["item"] for e in s.exceptions] == ["A-1"]
    assert sorted(d["item"] for d in s.disputed) == ["A-2", "A-9"]
    assert s.status == Status.REQUIRES_REVIEW
    assert _step("test", _result(["A-1"]), _result(["A-1"])).status == Status.VERIFIED
    alone = _step("test", _result(["A-1"]), None, None)
    assert not alone.exceptions and alone.disputed and alone.status == Status.REQUIRES_REVIEW
    assert _step("test", None, None).status == Status.UNRESOLVED


def test_a_figure_needs_two_workings_that_agree() -> None:
    s = _step("figure", _result(answers=[("Fee", 100.0)]), _result(answers=[("fee", 250.0)]), _result(answers=[("Fee", 100.2)]), figures=["Fee"])
    assert s.answers[0]["value"] in (100.0, 100.2) and s.answers[0]["agree"] == 2 and s.status == Status.VERIFIED
    twice = _step("figure", _result(answers=[("Fee", 100.0), ("Fee", 100.0)]), None, figures=["Fee"])
    assert not twice.answers, "one working that says it twice is still one working"
    s = _step("figure", _result(answers=[("Fee", 100.0)]), _result(answers=[("Fee", 250.0)]), figures=["Fee"])
    assert not s.answers and s.disputed[0]["values"] == [100.0, 250.0] and s.status == Status.REQUIRES_REVIEW


@pytest.mark.needs("sandbox")
def test_programs_run_without_network_or_the_users_files(folder: Path) -> None:
    mind = m.Mind(gateway=None, model="")
    mind.tables = {n: f.df for n, f in Evidence(folder).frames.items()}
    result, faults = mind._run('tested(trips_trips) if "trips_trips" in globals() else limitation("no table")')
    assert result and not faults
    for bad in ('import socket\nsocket.create_connection(("1.1.1.1", 80), 2)', f'print(open("{Path(__file__).resolve()}").read())',
                f'open("{folder}/x.txt", "w").write("x")'):
        result, faults = mind._run(bad)
        assert result is None and faults, bad


def test_linked_tables_are_joined_before_the_model_writes_anything(folder: Path) -> None:
    e = Evidence(folder)
    trips, rates = (next(f for f in e.frames.values() if c in f.kinds) for c in ("Trip No", "Standard km per litre"))
    column = f"{rates.name}: Standard km per litre"
    assert list(trips.df[column].iloc[:3]) == [4, 4.5, 4] and not trips.df[f"{rates.name}: found"].iloc[3]
    assert len(trips.df) == 12
    assert rates.df[f"{trips.name}: number of rows"].tolist() == [3, 3, 3, 0]
    assert rates.df[f"{trips.name}: total of Diesel (L)"].iloc[0] == trips.df["Diesel (L)"].iloc[[0, 4, 8]].sum()


@pytest.mark.needs("sandbox")
def test_amounts_are_compared_with_room_for_rounding(folder: Path) -> None:
    code = m.tidy('fails = (rows["a"] != rows["b"] * 0.4) | (rows["a"] > rows["b"] / 3)\nx = rows["s"] == "Yes"')
    assert "differs(" in code and "above(" in code and "== 'Yes'" in code
    mind = m.Mind(gateway=None, model="")
    mind.tables = {"t": pd.DataFrame({"n": ["1", "2", "3"], "a": [33.33, 40.0, None], "b": [100.0, 100.0, 5.0], "_row": [2, 3, 4]})}
    step = m.Step("T", "test", "q", "t", item="n")
    for by, code in (("reviewer", 'why = "w"\nbad = rows["a"].notna() & (rows["a"] != rows["b"] / 3)\namount = rows["a"] - rows["b"] / 3'),
                     ("preparer", 'def check(row):\n    if row["a"] is None:\n        return "does not apply"\n    if row["a"] != row["b"] / 3:\n        return "differs"')):
        whole, faults = mind._whole(step, by, code)
        result, faults = mind._run(whole)
        assert [f["item"] for f in result["flags"]] == ["2"] and result["tested"] == [3 if by == "reviewer" else 2], faults
    whole, _ = mind._whole(step, "preparer", 'def check(row):\n    return "x" if row["a"] > 1 else None')
    result, faults = mind._run(whole)
    assert result is None and "'3'" in faults[0] and "blank" in faults[0], "a blank that is not handled is named"


def test_column_names_nearly_right_are_put_right() -> None:
    frame = pd.DataFrame(columns=["No", "Hours", "staff: Grade", "staff: Name", "leavers: Name"])
    fixed = m.resolve('x = rows["log: Hours"] > 0\ny = rows["Grade"]\nz = rows["hours"]\nw = rows["Name"]\nv = row.get("log.No", 0)', "log", frame)
    assert fixed.splitlines() == ["x = rows['Hours'] > 0", "y = rows['staff: Grade']", "z = rows['Hours']", "w = rows['Name']", "v = row.get('No', 0)"]


def test_the_engine_names_repeats_and_unmatched_rows(tmp_path: Path) -> None:
    wb = Workbook()
    ws = wb.active
    ws.append(["Voucher No", "Payee", "Date", "Amount"])
    for i in range(14):
        ws.append([f"PV/{i + 1}", f"Payee {i}", dt.date(2025, 4, 1 + i), 100 * i + 50])
    ws.append(["PV/15", "Payee 3", dt.date(2025, 4, 4), 350])
    ws.append(["pv 7", "Payee 20", dt.date(2025, 5, 4), 975])
    wb.save(tmp_path / "vouchers.xlsx")
    found = {f.question: [x["item"] for x in f.found] for f in Evidence(tmp_path).facts}
    assert sorted(found["Is every Voucher No in vouchers used only once?"]) == ["PV/7", "pv 7"]
    assert sorted(found["Is any entry in vouchers recorded twice?"]) == ["PV/15", "PV/4"]


@pytest.mark.needs("sandbox")
def test_a_figure_for_each_party_is_confirmed_party_by_party() -> None:
    mind = m.Mind(gateway=None, model="")
    mind.tables = {"t": pd.DataFrame({"who": ["A", "B", "A"], "sale": [100.0, 50.0, 20.0], "_row": [2, 3, 4]})}
    step = m.Step("F", "figure", "q", figures=["Fee"], per={"Fee": "who"})
    code = 't["fee"] = t["sale"] * 0.1\nanswer_each(t, item="who", amount="fee", label="Fee")'
    results = [mind._run(mind._whole(step, "preparer", c)[0])[0] for c in (code, code.replace("0.1", "0.1 + (t['who'] == 'B')"))]
    step.workings = [{"by": "x", "code": "", "result": r, "attempts": 1, "problem": ""} for r in results]
    assert not m.same(step, *results) and m.same(step, results[0], results[0])
    m.settle(step)
    assert [(a["label"], round(a["value"], 2)) for a in step.answers] == [("Fee: A", 12.0)] and step.disputed[0]["label"] == "Fee: B"
    assert step.status == Status.REQUIRES_REVIEW


@pytest.mark.needs("sandbox")
def test_the_working_of_a_figure_is_kept_line_by_line() -> None:
    mind = m.Mind(gateway=None, model="")
    mind.tables = {"t": pd.DataFrame({"a": [100.0, 50.0], "_row": [2, 3]})}
    whole, _ = mind._whole(m.Step("F", "figure", "q", figures=["Fee"], per={}), "preparer", 'base = t["a"].sum()\nfee = base * 0.1\nanswer("Fee", fee)')
    result, faults = mind._run(whole)
    assert result["schedules"][0]["rows"] == [["Base", "t['a'].sum()", 150.0], ["Fee", "base * 0.1", 15.0]], faults


@pytest.mark.needs("sandbox")
def test_what_both_workings_pass_through_is_shown_and_a_value_overwritten_later_is_kept() -> None:
    mind = _mind_with({"a": [100.0, 50.0]})
    step = m.Step("F1", "figure", "q", figures=["Fee"])
    one = 'base = t["a"].sum()\nfee = base * 0.1\nfee -= 5\nanswer("Fee", fee)'
    two = 'total = 0\nfor r in records(t):\n    total += r["a"]\nmine = 7\ngross = total * 0.1\ndue = gross - 5\nanswer("Fee", due)'
    for by, code in (("preparer", one), ("reviewer", two)):
        result, faults = mind._run(mind._whole(step, by, code)[0])
        assert result, faults
        step.workings.append({"by": by, "code": code, "attempts": 1, "problem": "", "result": result})
    m.settle(step)
    assert step.answers[0]["value"] == 10.0
    assert [(x["label"], x["value"]) for x in m.on_the_way(step)] == [("Base", 150.0), ("Fee", 15.0)], "5 and 7 are not amounts both passed through"
    assert step.workings[1]["result"]["schedules"][0]["rows"][0] == ["Total", "adding up r['a']", 150.0]


def test_notes_that_do_not_apply_are_left_out() -> None:
    n = knowledge.Note("Rate", "x", jurisdiction="India", effective_from="2025-04-01", effective_to="2026-03-31")
    assert knowledge.applies(n, jurisdiction="India", on=dt.date(2025, 6, 1))
    assert not knowledge.applies(n, jurisdiction="Kenya") and not knowledge.applies(n, on=dt.date(2026, 6, 1))


def test_approved_notes_stay_in_their_engagement(tmp_path: Path) -> None:
    from audit_agent.agent.knowledge import KnowledgeStore
    store = KnowledgeStore(tmp_path / "k.sqlite3")
    record = store.create(title="Zebra crossing allowance", content="The zebra crossing allowance is 40 a day.", category="POLICY",
                           scope="ENGAGEMENT", engagement_id="one", provenance={"source": "client letter"})
    ask = lambda e: [n.title for n in knowledge.search("zebra crossing allowance", store=store, engagement_id=e)]
    assert "Zebra crossing allowance" not in ask("one"), "a pending note is not used"
    store.update(record["id"], {"status": "APPROVED"})
    assert "Zebra crossing allowance" in ask("one") and "Zebra crossing allowance" not in ask("two")


class Scripted:
    """Stands in for the model: a fixed understanding and plan, and the programs in turn."""

    def __init__(self, programs: list[str]):
        self.programs = programs

    def ask(self, call):
        if not call.schema:
            code = self.programs.pop(0) if len(self.programs) > 1 else self.programs[0]
            return Reply(f"```python\n{code}\n```", None, "x", "x", 0, {})
        p = call.schema["properties"]
        if "objective" in p:
            data = {"objective": "Check the trips", "find_exceptions": True, "figures": [], "missing": []}
        elif "tests" in p:
            data = {"tests": []}
        elif all(i.startswith("S") for i in p):
            data = {i: {"why": "a truck without a rate", "raise": True} for i in p}
        else:
            data = {i: {"kind": "definition or scope", "table": "trips", "item": "trips.Trip No", "question": "-", "looks_at": "-", "in_order_when": "-"}
                    for i in p}
            data[list(p)[-1]] |= {"kind": "condition the records can break", "question": "Do trips above 300 km have a second driver?",
                                  "looks_at": "Km above 300", "in_order_when": "there is a second driver"}
        return Reply("", data, "x", "x", 0, {})


@pytest.mark.needs("sandbox")
def test_an_assignment_end_to_end_with_a_scripted_model(folder: Path, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(maker, "choose_model", lambda: ("scripted", ""))
    right = 'def check(row):\n    return "above 300 km with one driver" if row["Km"] > 300 else None'
    second = '# breaks the rule when Km is above 300\nbad = rows["Km"] > 300\nwhy = "above 300 km"\namount = None'
    out = tmp_path / "out" / "wp.xlsx"
    done = m.work("check the trips against the policy", [(p, p.name) for p in sorted(folder.iterdir()) if p.is_file()],
                  gateway=Scripted([right.replace("> 300", "> 307"), right, second]), home=tmp_path / "home", out_path=out)
    by_engine, by_model = (next(s for s in done.steps if s.kind == k) for k in ("match", "test"))
    assert done.status == "verified" and [e["item"] for e in by_model.exceptions] == ["TR-12"]
    assert by_engine.exceptions and not by_engine.workings
    assert by_model.workings[0]["attempts"] == 2, "the invented 307 was sent back"
    assert "TR-12" in done.reply and "row 16" in done.reply and out.exists()


def test_a_reply_says_what_was_not_confirmed(folder: Path) -> None:
    s = _step("test", _result(["A-1"]), _result([]))
    done = m.Done(steps=[s], understanding={"missing": ["The rate card is not in the files"]}, objective="x")
    e = Evidence(folder)
    m.conclude(done, e)
    text = deliver.reply(done, e)
    assert "No confirmed exception" in text and "A-1" in text and "Needs your check" in text and "rate card" in text
    assert done.status == "requires_review"


def _mind_with(rows: dict, name: str = "t") -> m.Mind:
    mind = m.Mind(gateway=None, model="")
    mind.tables = {name: pd.DataFrame({**rows, "_row": range(2, 2 + len(next(iter(rows.values()))))})}
    return mind


def test_a_total_the_user_names_is_added_up_by_the_engine_as_one_working() -> None:
    from types import SimpleNamespace
    mind = _mind_with({"who": ["A", "B"], "Gross Pay": [100.0, 50.0]})
    mind.evidence = SimpleNamespace(frames={"t": SimpleNamespace(kinds={"who": "text", "Gross Pay": "number"})})
    step = m.Step("F1", "figure", "q", figures=["Total Gross Pay"])
    mind.request = "Also confirm the total gross pay for the month."
    assert mind._stated_totals(step)["result"]["answers"][0]["value"] == 150.0
    mind.request = "How much gross pay is not allowed by the policy?"
    assert mind._stated_totals(step) is None, "a total that was not asked for by name is not offered"
    step.workings = [{"by": "engine", "code": "", "attempts": 1, "problem": "", "result": _result(answers=[("Total Gross Pay", 150.0)])}]
    m.settle(step)
    assert not step.answers and step.disputed, "the engine's total alone confirms nothing"


def test_a_program_that_raises_nearly_everything_is_outvoted() -> None:
    few, all_ = _result(["A"]), _result([f"R{i}" for i in range(9)])
    for x in (few, all_):
        x["tested"] = [10]
    step = m.Step("T", "test", "q", table="t", item="id")
    step.workings = [{"by": b, "code": "", "attempts": 1, "problem": "", "result": x} for b, x in (("preparer", all_), ("reviewer", few), ("third", few))]
    m.settle(step)
    assert [e["item"] for e in step.exceptions] == ["A"] and not step.disputed and "set aside" in step.note
    assert step.status == Status.VERIFIED


def test_records_in_order_by_the_words_of_the_rule_are_not_called_exceptions() -> None:
    from types import SimpleNamespace
    mind = _mind_with({"id": ["A"]})
    mind._basis_ids = lambda: {"R1": "Overtime is payable only to grades W1 and W2."}
    for verdict, left in (("in order", 0), ("breaks the rule", 3)):
        step = m.Step("T", "test", "q", table="t", item="id", basis=["R1"], status=Status.VERIFIED)
        step.exceptions = [{"item": i, "why": "x", "record": {"grade": "W1"}} for i in "ABC"]
        mind._ask = lambda *a, **k: {"verdict": verdict}
        mind._hold(step)
        assert len(step.exceptions) == left and len(step.disputed) == 3 - left


@pytest.mark.needs("sandbox")
def test_figures_are_worked_out_in_order_and_each_builds_on_the_confirmed_ones(tmp_path: Path) -> None:
    write_files(tmp_path)
    mind = _mind_with({"id": ["A", "B"], "Sales": [150.0, 50.0]})
    mind.evidence, mind.methods = Evidence(tmp_path), []
    mind.request, mind.known = "What fee is due after the advance?", {0.1, 5.0}
    steps, _ = mind.plan({"objective": "o", "find_exceptions": False, "missing": [], "figures": [
        {"name": "Net Base", "meaning": "sales", "role": "a step on the way", "for_each": "one amount"},
        {"name": "Fee", "meaning": "10% of the base", "role": "a step on the way", "for_each": "one amount"},
        {"name": "Fee due", "meaning": "the fee less the advance of 5", "role": "what the user wants to know", "for_each": "one amount"}]})
    assert [(s.id, s.figures, list(s.after)) for s in steps] == [("F1", ["Net Base"], []), ("F2", ["Fee"], ["Net Base"]), ("F3", ["Fee due"], ["Net Base", "Fee"])]
    a, b = _result(answers=[("Net Base", 200.0)]), _result(answers=[("Net Base", 200.2)])
    steps[0].workings = [{"by": x, "code": "", "result": r, "attempts": 1, "problem": ""} for x, r in (("preparer", a), ("reviewer", b))]
    m.settle(steps[0])
    mind._keep(steps[0])
    assert mind.sure == {"Net Base": 200.0} and 200.0 in mind.known
    assert "nothing of them belongs in it: Fee; Fee due" in mind._task(steps[0])
    asked = mind._task(steps[1])
    assert 'confirmed["Net Base"]: 200' in asked and "Not confirmed" not in asked and "Not confirmed yet" in mind._task(steps[2])
    result, faults = mind._run(mind._whole(steps[1], "preparer", 'fee = confirmed["net base"] * 0.1\nanswer("Fee", fee)')[0])
    assert result["answers"][0]["value"] == 20.0 and not mind._doubts(steps[1], result, False), faults
    against = _result(answers=[("Net Base", 195.0), ("Fee", 19.5)])
    assert "confirmed as 200" in mind._doubts(steps[1], against, False)[0], "a program may not change what is confirmed"


@pytest.mark.needs("sandbox")
def test_a_row_without_its_record_in_the_other_table_is_left_to_the_matching_test() -> None:
    rows = {"id": ["A", "B", "C"], "paid": [5.0, 5.0, 5.0], "staff: Grade": ["W1", None, "M1"], "staff: found": [True, False, True]}
    mind = _mind_with(rows)
    step = m.Step("T", "test", "q", table="t", item="id")
    columns = 'why = "x"\nbad = rows["paid"] > 0 & (rows["staff: Grade"] != "W1")'
    check = 'def check(row):\n    return None if row["staff: Grade"] == "W1" else "not allowed"'
    for by, code in (("reviewer", columns), ("preparer", check)):
        result, faults = mind._run(mind._whole(step, by, code)[0])
        assert [f["item"] for f in result["flags"]] == ["C"], (by, faults)
    asks = check.replace('row["staff: Grade"] == "W1"', 'row["staff: found"] and row["staff: Grade"] == "W1"')
    result, _ = mind._run(mind._whole(step, "preparer", asks)[0])
    assert [f["item"] for f in result["flags"]] == ["B", "C"], "a test that asks for the record itself keeps those rows"


def test_a_step_on_the_way_does_not_hold_up_what_the_user_asked_for(tmp_path: Path) -> None:
    write_files(tmp_path)
    on_the_way = _step("figure", _result(answers=[("Restated value", 10.0)]), _result(answers=[("Restated value", 99.0)]), figures=["Restated value"],
                       steps_on_the_way=["Restated value"])
    asked = _step("figure", _result(answers=[("Net gain", 5.0)]), _result(answers=[("Net gain", 5.0)]), figures=["Net gain"])
    assert on_the_way.status == Status.REQUIRES_REVIEW and asked.status == Status.VERIFIED
    done = m.Done(run_id="x", steps=[on_the_way, asked], understanding={})
    m.conclude(done, Evidence(tmp_path))
    assert [a["label"] for a in done.answers] == ["Net gain"] and not done.disputed and done.status == "verified"
    asked.status = Status.REQUIRES_REVIEW
    m.conclude(done, Evidence(tmp_path))
    assert len(done.disputed) == 1 and done.status == "requires_review", "it is shown when what it leads to is open too"


def test_receivables_and_payables_added_up_alike_are_questioned() -> None:
    tables = {"items": pd.DataFrame({"Doc": ["1", "2", "3"], "Type": ["Receivable", "Payable", "Payables"], "Gain": [1.0, 2.0, 3.0]}),
              "bank": pd.DataFrame({"Dr/Cr": ["Dr", "Cr"], "Amount": [1.0, 2.0]}), "plain": pd.DataFrame({"Kind": ["Rent", "Fuel"], "Amount": [1.0, 2.0]})}
    assert "opposite directions" in m.opposites('answer("Net", items["Gain"].sum())', tables)[0]
    assert "Dr" in m.opposites('answer("Net", bank["Amount"].sum())', tables)[0]
    assert not m.opposites('answer("Net", items[items["Type"] == "Receivable"]["Gain"].sum())', tables)
    assert not m.opposites('answer("Total", plain["Amount"].sum())', tables)


def test_records_that_hold_both_sides_of_a_listed_pair_are_found_in_either_layout(tmp_path: Path) -> None:
    held = {"u1": ["Create Vendor", "Approve Payment"], "u2": ["Create Vendor"], "u3": ["Post Journal", "Reports"], "u4": ["Reports"],
            "u5": ["Approve Payment", "Reports"], "u6": ["Reports", "Create Vendor"], "u7": ["Post Journal"], "u8": ["Approve Journal"]}
    pairs = [["First duty", "Second duty", "Reason"], ["create vendor", "Approve payment", "self-dealing"], ["Post Journal", "Approve Journal", "no review"]]
    layouts = {"cell": [["User", "Duties"], *[[u, "; ".join(d)] for u, d in held.items()]],
               "rows": [["User", "Duty"], *[[u, d] for u, duties in held.items() for d in duties]]}
    for name, rows in layouts.items():
        wb = Workbook()
        wb.active.title = "Access"
        for row in rows:
            wb.active.append(row)
        sheet = wb.create_sheet("Not together")
        for row in pairs:
            sheet.append(row)
        (tmp_path / name).mkdir()
        wb.save(tmp_path / name / "access.xlsx")
        facts = [f for f in Evidence(tmp_path / name).facts if "both values" in f.text]
        assert [[x["item"] for x in f.found] for f in facts] == [["u1"]], (name, [f.text for f in facts])
        assert "self-dealing" in facts[0].found[0]["why"]


def test_forgotten_brackets_around_a_comparison_are_put_back() -> None:
    for written, meant in (('x = a > 0 & (b == 1)', '(a > 0) & (b == 1)'), ('x = (b == 1) & a > 0', '(b == 1) & (a > 0)'),
                           ('x = a > 0 & b < 5', '(a > 0) & (b < 5)'), ('x = a > 0 & (b == 1) | (c == 2)', '((a > 0) & (b == 1)) | (c == 2)'),
                           ('x = (a & b) == False', '(a & b) == False'), ('x = a > 0 & b & c >= 7', '((a > 0) & b) & (c >= 7)'),
                           ('x = (a > 0) & (b < 5)', '(a > 0) & (b < 5)')):
        import ast
        got = ast.unparse(m._Brackets().visit(ast.parse(written)))
        assert got == "x = " + ast.unparse(ast.parse(meant)), written


def test_the_period_a_sheet_covers_is_read_from_its_name_or_heading() -> None:
    told = {"Mar-26": ("2026-03-01", "2026-03-31"), "Salary register March 2026": ("2026-03-01", "2026-03-31"),
            "Purchases from 01/04/2025 to 31/03/2026": ("2025-04-01", "2026-03-31"), "For the year ended 31st March, 2026": ("2025-04-01", "2026-03-31"),
            "Sales FY 2025-26": ("2025-04-01", "2026-03-31"), "Quarter ended 30 June 2025": ("2025-04-01", "2025-06-30"),
            "Rent Apr-25 to Jun-25": ("2025-04-01", "2025-06-30")}
    for text, (a, b) in told.items():
        found = period_covered(text)
        assert found and (f"{found[0]:%Y-%m-%d}", f"{found[1]:%Y-%m-%d}") == (a, b), (text, found)
    for text in ("Debtors as at 31 March 2026", "Users", "Plot 2025-31", "Mayur 24 Ltd"):
        assert period_covered(text) is None, text


def test_dates_outside_the_period_a_table_covers_are_seen(tmp_path: Path) -> None:
    wb = Workbook()
    wb.active.title = "Mar-26"
    wb.active.append(["Staff No", "Paid"])
    staff = wb.create_sheet("Staff")
    staff.append(["Staff No", "Joined", "Left on"])
    for i in range(20):
        wb.active.append([f"S{i:02d}", 1000 + i])
        staff.append([f"S{i:02d}", dt.date(2026, 4, 2) if i == 7 else dt.date(2020, 1, 1 + i),
                      dt.date(2026, 1, 31) if i == 3 else dt.date(2026, 4, 15) if i == 4 else None])
    wb.save(tmp_path / "pay.xlsx")
    evidence = Evidence(tmp_path)
    seen = [([x["item"] for x in f.found], f.found[0]["why"]) for f in evidence.facts if "covers March 2026" in f.text]
    assert seen == [(["S07"], "Joined is 02 April 2026, after March 2026"), (["S03"], "Left on is 31 January 2026, before March 2026")]
    mind = _mind_with({"id": ["A"]})
    mind.evidence = evidence
    code = 'def check(row):\n    return "x" if row["Left on"] else None'
    flagged = lambda *items: {"flags": [{"item": i, "why": "", "amount": None, "record": {"Left on": "2026-04-15"}} for i in items]}
    asked = mind._other_side(code, flagged("S04"))
    assert asked and "S04" in asked[0] and "S03" in asked[0], "the other side of the same date is questioned once"
    step = _step("test", flagged("S04") | {"tested": [20], "limitations": []}, flagged("S04") | {"tested": [20], "limitations": []})
    for w in step.workings:
        w["code"] = code
    assert step.exceptions
    mind._hold(step)
    assert not step.exceptions and [d["item"] for d in step.disputed] == ["S04"] and step.status == Status.REQUIRES_REVIEW, "and is no finding if it stays"
    assert not mind._other_side(code, flagged("S03", "S04")) and not mind._other_side(code.replace("Left on", "Paid"), flagged("S04"))



def test_a_figure_sees_its_own_rules_and_no_rule_is_lost(tmp_path: Path) -> None:
    write_files(tmp_path)
    mind = _mind_with({"id": ["A"], "Sales": [150.0]})
    mind.evidence, mind.methods, mind.request = Evidence(tmp_path), [], "What fee is due?"
    ids = [r.id for r in mind._bearing()]
    assert len(ids) >= 2
    figure = lambda name, rules: {"name": name, "meaning": "-", "role": "what the user wants to know", "for_each": "one amount", "rules": rules}
    steps, _ = mind.plan({"objective": "o", "find_exceptions": False, "missing": [], "figures": [figure("Fee", ids[:1]), figure("Fee due", [])]})
    assert steps[0].basis == ids[:1] and steps[1].basis == ids[1:], "what no figure claims goes to the last one"
    steps, _ = mind.plan({"objective": "o", "find_exceptions": False, "missing": [], "figures": [figure("Fee", []), figure("Fee due", [])]})
    assert [s.basis for s in steps] == [ids, ids], "without any claim every figure sees them all"


def test_a_heading_with_a_date_is_no_rule_and_a_meaning_that_repeats_the_name_is_asked_again() -> None:
    from audit_agent.genesis.evidence import Rule
    assert not binding(Rule("R1", "Open foreign currency items as at 31 March 2026", "a.xlsx › Items"))
    assert binding(Rule("R1", "The grant covers expenditure from 1 April 2025 to 31 December 2025.", "letter.docx paragraph 2"))
    assert binding(Rule("R1", "Rate for the year 2025-26: 12% of net sales", "a.xlsx › Items"))
    mind, asked = _mind_with({"id": ["A"]}), []
    mind.request = "Tell me the net exchange gain or loss to book"
    mind._ask = lambda text, schema, **_: asked.append(list(schema["properties"])) or {n: "restated value less book value" for n in schema["properties"]}
    figures = [{"name": "Restated value", "meaning": "FC Amount x closing rate"}, {"name": "Net gain or loss", "meaning": "The net exchange gain or loss to book."}]
    mind._define(figures)
    assert asked == [["Net gain or loss"]] and [f["meaning"] for f in figures] == ["FC Amount x closing rate", "restated value less book value"]


def test_a_record_confirmed_under_one_rule_is_not_put_up_for_checking_under_another() -> None:
    first = _step("test", _result(["E1"]), _result(["E1"]))
    other = _step("test", _result(["E1"]), _result([]), _result([]))
    open_ = _step("test", _result(["E1", "E2"]), _result([]), _result([]))
    first.id, other.id, open_.id = "T1", "T2", "T3"
    assert other.status == Status.REQUIRES_REVIEW
    m.merge_repeats([first, other, open_])
    assert not other.disputed and other.status == Status.VERIFIED and "already raised in T1" in other.note
    assert [d["item"] for d in open_.disputed] == ["E2"] and open_.status == Status.REQUIRES_REVIEW


def test_reasons_read_like_a_person_wrote_them() -> None:
    from audit_agent.genesis.deliver import _reason
    for raw, shown in {"on 2025-03-22 00:00:00, outside": "on 22 Mar 2025, outside", "Total (245000.0) over 200000.5.": "Total (245,000) over 200,000.50",
                       "rate 144.23076923 for 12.5 hours": "rate 144.23 for 12.5 hours", "clause 4.2, TC/2505.1, 10.0.0.1": "clause 4.2, TC/2505.1, 10.0.0.1"}.items():
        assert _reason({"why": raw}) == shown


def test_two_sentences_with_the_same_test_make_one_step(tmp_path: Path) -> None:
    write_files(tmp_path)
    mind = _mind_with({"id": ["A"]})
    mind.evidence, mind.methods, mind.request = Evidence(tmp_path), [], "Check the trips against the policy"
    rules = [r.id for r in mind.evidence.relevant_rules(mind.request) if binding(r)]
    assert len(rules) >= 2
    one = {"kind": "condition the records can break", "table": "trips", "item": "trips.Trip No", "question": "Is there a second driver above 300 km?"}
    mind._ask = lambda text, schema, **_: ({"tests": []} if "tests" in schema["properties"] else
                                           {k: {"why": "-", "raise": False} if k.startswith("S") else dict(one) for k in schema["properties"]})
    steps, _ = mind.plan({"objective": "o", "find_exceptions": True, "missing": [], "figures": []})
    assert len(steps) == 1 and set(rules) <= set(steps[0].basis)


def test_one_rule_in_two_sentences_is_reported_once() -> None:
    first, again, other = (_step("test", _result(["A1", "A2"]), _result(["A1", "A2"])) for _ in range(3))
    for s, n, basis, question in ((first, "T1", ["R2", "R3"], "Is the voucher date within the period?"), (again, "T2", ["R3", "R2"], "May it be claimed?"),
                                  (other, "T3", ["R7"], "Does somebody else approve payments?")):
        s.id, s.basis, s.question = n, basis, question
    m.merge_repeats([first, again, other])
    assert first.exceptions and not again.exceptions and "reported there" in again.note and other.exceptions


@pytest.mark.needs("sandbox")
def test_rates_by_slab_are_worked_out_by_the_engine_and_a_figure_outside_them_is_questioned() -> None:
    from types import SimpleNamespace
    from audit_agent.genesis.evidence import Rule
    mind = _mind_with({"id": ["A", "B"], "Sales": [3000.0, 2000.0]})
    slabs = "The fee is 8% on the first Rs 2,000 of sales, 10% on the next Rs 1,500, and 12% above that."
    mind.evidence = SimpleNamespace(rules=[Rule("R1", slabs, "a.txt"), Rule("R2", "An advance of Rs 170 paid on signing is adjusted against the fee.", "a.txt")])
    mind.request, mind.sure, mind.known = "What do we owe?", {"Net sales": 5000.0}, m.known_numbers(slabs) | {170.0, 5000.0}
    right = 'answer("Fee", by_slab(confirmed["Net sales"], (0, 2000, 0.08), (2000, 3500, 0.10), (3500, None, 0.12)))'
    assert not m.check_program(right, mind.tables, mind.known), "the end of the second slab is a sum, not an invention"
    step = m.Step("F2", "figure", "q", figures=["Fee"], basis=["R1"], after={"Net sales": "-"}, later=["Fee due"])
    result, faults = mind._run(mind._whole(step, "preparer", right)[0])
    assert result["answers"][0]["value"] == 160 + 150 + 180 and result["schedules"][0]["title"] == "Rates by slab", faults
    assert not mind._questions(step, right, result)
    wrong = 'n = confirmed["Net sales"]\nfee = 0.12 * (n - 3500) + 0.10 * 0 + 0.08 * 0 - 170\nanswer("Fee", fee)'
    result, _ = mind._run(mind._whole(step, "preparer", wrong)[0])
    said = " ".join(mind._questions(step, wrong, result))
    assert "by_slab" in said and "0.20% of Net sales" in said and "advance of Rs 170" in said
    own = 'def by_slab(amount, *slabs):\n    return 0.1 * amount\nanswer("Fee", by_slab(confirmed["Net sales"], (0, 2000, 0.08)))'
    clean = m.with_given(own)
    assert "return 0.1" not in clean and mind._run(mind._whole(step, "preparer", clean)[0])[0]["answers"][0]["value"] == 160, "the tested function runs, not a copy"
    for bad in ("(0, 2000, 0.08), (1500, None, 0.1)", "(0, 2000, 8)"):
        assert "by_slab" in mind._run(f"answer('x', by_slab(5000, {bad}))")[1][0]
    step.basis = ["R1"]
    mind.methods = []
    assert "by_slab(" in mind._task(step) and "by_slab" not in m.SYSTEM
    step.basis = ["R2"]
    assert "by_slab" not in mind._task(step), "a helper is offered only where the rule calls for it"
    assert not m.slab_rates("House rent allowance is 40% of basic, provident fund 12%."), "two rates are not yet slabs"


@pytest.mark.needs("sandbox")
def test_a_table_that_cannot_be_kept_never_costs_the_result() -> None:
    mind = _mind_with({"id": ["A", "B"], "Sales": [150.0, 50.0]})
    code = ('schedule("Net Sales calculation")\nschedule([["a", 1], ["b"]], 5, "x", total=1)\nschedule(t, "Sales")\nschedule({"a": [1], "b": [1, 2]}, "uneven")\n'
            'answer("Net", t["Sales"].sum())')
    result, faults = mind._run(code)
    assert result and result["answers"][0]["value"] == 200.0 and "Sales" in [x["title"] for x in result["schedules"]], faults


@pytest.mark.needs("sandbox")
def test_a_slip_in_the_amount_does_not_cost_the_test() -> None:
    mind = _mind_with({"id": ["A", "B"], "Rate": [3000.0, 7000.0]})
    step = m.Step("T", "test", "q", table="t", item="id")
    whole, faults = mind._whole(step, "reviewer", 'bad = rows["Rate"] > 6000\nwhy = "above 6,000"\namount = by_slab(rows["Rate"], kind="x")')
    result, faults = mind._run(whole)
    assert result and [(f["item"], f["amount"]) for f in result["flags"]] == [("B", None)], faults


def test_a_status_that_contradicts_another_list_is_seen_and_chance_is_not(tmp_path: Path) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    bills, paid = wb.active, wb.create_sheet("Payments")
    bills.title = "Bills"
    bills.append(["Bill No", "Vendor", "State", "Branch"])
    paid.append(["Bill No", "Paid on"])
    for n in range(1, 31):
        settled = n <= 9
        state = "Settled" if settled and n not in (4, 7) else "Open"
        bills.append([f"B-{n:03}", f"Vendor {n}", state, ["North", "South", "East"][n % 3]])
        if settled:
            paid.append([f"B-{n:03}", f"2025-08-{n:02}"])
    wb.save(tmp_path / "bills.xlsx")
    said = [f for f in Evidence(tmp_path).facts if "only for records" in f.text]
    assert len(said) == 1 and '"State" is Settled' in said[0].text, [f.text for f in said]
    assert [x["item"] for x in said[0].found] == ["B-004", "B-007"]
    assert "Paid on 04 August 2025" in said[0].found[0]["why"] and "State is Open" in said[0].found[0]["why"]


def _raised(by: str, items: list[str], rows: int = 20) -> dict[str, Any]:
    return {"by": by, "code": "", "attempts": 1, "problem": "", "result": {
        "answers": [], "each": [], "schedules": [], "limitations": [], "tested": [rows],
        "flags": [{"item": i, "why": "w", "amount": None, "record": {"id": i}} for i in items]}}


def test_a_working_that_raises_nearly_everything_confirms_nothing() -> None:
    everything = [f"R{n}" for n in range(20)]
    step = m.Step("T1", "test", "q", table="t", item="id", workings=[_raised("preparer", ["R3"]), _raised("reviewer", everything), _raised("third", ["R9"])])
    m.settle(step)
    assert not step.exceptions and {d["item"] for d in step.disputed} == {"R3", "R9"} and "20 of 20 rows was set aside" in step.note
    both = m.Step("T2", "test", "q", table="t", item="id", workings=[_raised("preparer", everything), _raised("reviewer", everything)])
    m.settle(both)
    assert len(both.exceptions) == 20, "when every working raises most of them, most of them may well be wrong"


def test_a_fresh_working_replaces_one_that_was_set_aside() -> None:
    mind = _mind_with({"id": [f"R{n}" for n in range(20)]})
    told = iter([["R3"], [f"R{n}" for n in range(20)], ["R9"], ["R3"]])
    mind._working = lambda step, by, temperature, extra="": _raised(by, next(told))
    mind._hold = lambda step: None
    step = m.Step("T1", "test", "q", table="t", item="id")
    mind.do(step)
    assert len(step.workings) == 4 and [e["item"] for e in step.exceptions] == ["R3"]
    assert "20 of 20 rows was set aside" in step.note and "raised 1 of 20 rows and was set aside" in step.note, "what was left out is said"


def test_a_test_whose_records_stand_under_another_is_not_called_clean() -> None:
    one = m.Step("T1", "test", "Is overtime paid only to workers?", table="t", item="id", basis=["R1"], workings=[_raised("a", ["R3"]), _raised("b", ["R3"])])
    two = m.Step("T2", "test", "Is no overtime paid to managers?", table="t", item="id", basis=["R1"], workings=[_raised("a", ["R3"]), _raised("b", ["R3"])])
    for s in (one, two):
        m.settle(s)
    m.merge_repeats([one, two])
    assert one.exceptions and not two.exceptions and deliver.repeats(two) and not deliver.repeats(one)



def test_amounts_in_different_units_are_not_held_against_each_other() -> None:
    import ast
    said = lambda code: m.mixed_units(ast.parse(code))
    assert '1 MT is 1,000 Kg' in said('billed = row["Qty MT"]\nnet = row["register: Net (Kg)"]\nif billed > net * 1.005:\n    pass')[0]
    assert said('bad = rows["Qty MT"] > (1 + 0.005) * rows["register: Net (Kg)"]') and said('x = above(row["Time (hrs)"], row["Allowed minutes"])')
    assert not said('bad = rows["Qty MT"] > rows["Net (Kg)"] / 1000 * 1.005'), "converted"
    assert not said('net = rows["Net (Kg)"] / 1000\nbad = rows["Qty MT"] - net > 0.5'), "converted before"
    assert not said('a = row["Rate per MT"] > row["Net (Kg)"]\nb = row["Gross Kg"] - row["Tare (Kg)"]'), "a rate, and one unit"
    mind = _mind_with({"id": ["A"], "Qty MT": [2.0], "Net (Kg)": [1900.0]})
    assert "1 MT is 1,000 Kg" in m.check_program('bad = rows["Qty MT"] > rows["Net (Kg)"]', mind.tables, mind.known)[0]


def test_calendar_and_clock_numbers_are_not_inventions() -> None:
    known = m.known_numbers("Applications received up to 3.00 pm on a business day get that day's price.")
    assert 15.0 in known and not m.check_program('late = rows["At"].dt.hour >= 15\nbad = rows["On"].dt.weekday >= 5', {}, known)
    assert m.check_program('bad = rows["Fee"] > 43', {}, known), "elsewhere a number still has to come from the evidence"


def _understands(folder: Path, request: str, replies: list[dict[str, Any]]) -> tuple[dict[str, Any], list[str]]:
    mind, asked = _mind_with({"id": ["A"]}), []
    mind.evidence, mind.methods, mind.request = Evidence(folder), [], request
    told = iter(replies)
    mind._ask = lambda text, schema, **_: (asked.append(text), next(told))[1]
    return mind.understand(), asked


def test_an_amount_the_user_asked_for_is_never_dropped_silently(folder: Path) -> None:
    nothing = {"objective": "Check the diesel", "find_exceptions": True, "figures": [], "missing": []}
    figure = {"name": "Diesel to recover", "meaning": "litres above the standard, added up", "rules": [], "role": "a step on the way", "for_each": "one amount"}
    request = "Check the diesel against the policy and tell me how much to recover"
    said, _ = _understands(folder, request, [dict(nothing), {"words": "how much to recover", "figures": [figure]}])
    assert [f["name"] for f in said["figures"]] == ["Diesel to recover"] and said["figures"][0]["role"] == "what the user wants to know"
    said, _ = _understands(folder, request, [{**nothing, "missing": []}, {"words": "how much to recover", "figures": []}])
    assert "how much to recover" in said["missing"][0]
    said, asked = _understands(folder, "Check the trips against the policy", [{**nothing, "missing": []}])
    assert not said["figures"] and len(asked) == 1, "a plain review costs no second question"


def test_comparing_lists_alone_is_not_called_verified(folder: Path) -> None:
    step = m.Step("T1", "match", "Is every truck in the list?", table="trips", item="id", status=Status.VERIFIED)
    done = m.Done(objective="o", understanding={"find_exceptions": True, "missing": [], "figures": []}, steps=[step])
    m.conclude(done, Evidence(folder))
    assert done.status == Status.REQUIRES_REVIEW.value and "No rule or condition was tested" in done.limitations[0]


def test_loading_the_engine_writes_no_file(tmp_path: Path) -> None:
    import subprocess
    import sys
    subprocess.run([sys.executable, "-c", "import audit_agent.genesis.desk"], cwd=tmp_path, check=True, env={"PYTHONPATH": str(Path(m.__file__).parents[2])})
    assert not list(tmp_path.iterdir())


def test_the_part_over_a_limit_is_known_as_the_money_at_stake() -> None:
    for request in ("list the claims which are not ok, also how much hotel cost is over the limit in total", "how much should we hold back on these bills",
                    "are we overbilled, and how much do we recover"):
        assert any("not the whole amount" in n.text for n in knowledge.search(request)), request


@pytest.mark.needs("sandbox")
def test_a_value_of_one_row_is_no_step_and_durations_read_as_days() -> None:
    mind = _mind_with({"rate": [7000.0, 5000.0]})
    code = 'over = 0\nfor r in records(t):\n    nightly = r["rate"]\n    if nightly > 6000:\n        over += nightly - 6000\nanswer("Over", over)'
    rows = mind._run(mind._whole(m.Step("F1", "figure", "q", figures=["Over"]), "preparer", code)[0])[0]["schedules"][0]["rows"]
    assert [r[0] for r in rows] == ["Over"], rows
    assert deliver._reason({"why": "submitted 64 days 00:00:00 days after trip end"}) == "submitted 64 days after trip end"

