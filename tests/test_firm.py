"""The name of the firm is a setting of the computer, never a part of the program."""

import json
import re
import subprocess
from pathlib import Path

import pytest
from openpyxl import load_workbook
from test_checks_and_status import book
from test_planner import Scripted, files

from audit_agent import firm
from audit_agent.genesis import paper, runner
from audit_agent.genesis.evidence import Evidence
from audit_agent.genesis.planner import Column, Plan, Sheet
from audit_agent.workpapers import maker, wp
from audit_agent.workpapers.readers import Inputs

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def named(tmp_path, monkeypatch):
    """A computer with the setting of a made-up firm."""
    file = tmp_path / "firm.json"
    monkeypatch.setenv("GENESIS_FIRM_FILE", str(file))

    def write(text):
        file.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return write


def test_without_the_file_or_with_a_broken_one_the_name_is_neutral(named):
    assert firm.heading() == ("Audit firm", "Chartered Accountants")
    for broken in ("{not json", "[]", "3", "{}", '{"name": ""}', '{"name": null}'):
        named(broken)
        assert firm.heading() == ("Audit firm", "Chartered Accountants"), broken


def test_the_file_decides_and_is_read_again(named):
    named({"name": "  Mehta   & Rao LLP ", "what_it_is": "Cost Accountants"})
    assert firm.heading() == ("Mehta & Rao LLP", "Cost Accountants")
    named({"name": "Mehta & Rao LLP"})
    assert firm.heading() == ("Mehta & Rao LLP", "Chartered Accountants")


def test_every_working_paper_carries_it(named, tmp_path):
    named({"name": "Mehta & Rao LLP", "what_it_is": "Chartered Accountants"})
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "list.csv").write_text("Name,Amount\nA,1\nB,2\nC,3\n")
    data = Inputs(str(tmp_path / "in"))
    book = wp.Book()
    maker.write_procedures(book, [], data)
    assert [book.sheet.cell(n, 1).value for n in (1, 2)] == ["Mehta & Rao LLP", "Chartered Accountants"]
    for statements in (True, False):
        guide = wp.guide(statements, firm.heading())
        assert '["Mehta & Rao LLP", "Chartered Accountants", data.client' in guide and "{firm}" not in guide and "{what_it_is}" not in guide
        assert "Audit firm" in wp.guide(statements)


@pytest.mark.needs("sandbox")
def test_the_tables_of_a_plan_carry_it(named, tmp_path):
    named({"name": "Mehta & Rao LLP"})
    found = Evidence(files(bills=book(Bills=[["Bill No", "Amount"], ["B1", 100], ["B2", 250], ["B3", 90]])), quick=True)
    frames = list(found.frames.values())
    one = Sheet("Table", tables=[frames[0].name], columns=[Column("Bill No", "copy", "Bill No"), Column("Amount", "copy", "Amount")], each_row="")
    whole = Plan("a table please", sheets=[one])
    made = runner.make_sheet(whole, one, frames, found.files, None, gateway=Scripted(), engagement_id="t")
    done = paper.write(tmp_path / "out.xlsx", whole, [made])
    assert paper.verify(done) == []
    for sheet in load_workbook(done.path):
        assert [sheet.cell(n, 1).value for n in (1, 2)] == ["Mehta & Rao LLP", "Chartered Accountants"], sheet.title


def test_no_name_of_a_firm_is_in_the_program_and_the_file_is_never_committed():
    listed = subprocess.run(["git", "ls-files", "audit_agent"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    for path in listed:
        if path.endswith((".py", ".md", ".json", ".html")) and path != "audit_agent/firm.py":
            text = (ROOT / path).read_text(encoding="utf-8")
            assert not re.search(r"\b[A-Z][\w.]*(?:\s+[A-Z][\w.]*)*\s+(?:&|and)\s+Co\.?\s+LLP\b", text), f"{path} names a firm"
    assert subprocess.run(["git", "check-ignore", "-q", "firm.json"], cwd=ROOT).returncode == 0
    assert "firm.json" not in subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split("\n")
    assert set(json.loads((ROOT / "firm.example.json").read_text())) == {"name", "what_it_is"}
