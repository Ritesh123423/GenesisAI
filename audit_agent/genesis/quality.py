"""Independent quality reviewer.

It does not trust the other agents. It opens the client's original files itself (not through the shared reader)
and the finished working paper, and re-performs the work:

* every figure in the working paper equals the client cell it cites;
* every movement formula is present, points at its own row, and gives the movement the analysis reported;
* every "significant" mark agrees with the stated threshold;
* every driver set adds up to the face figure it explains;
* every exception and observation carries a reference;
* any explanation written by a language model contains only figures that appear in the evidence;
* the file opens and holds the sheets it should.

The result is VERIFIED only when nothing is wrong; otherwise REQUIRES_REVIEW with the list of problems.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .agents import Agent, InvestigationAgent, VarianceAgent
from .contracts import AgentResult, Status

REF = re.compile(r"^(?P<file>.+?) › (?P<sheet>.+)!(?P<cell>[A-Z]{1,3}\d+)$")


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= max(0.006, abs(b) * 1e-6)


class SourceCells:
    """Reads cited cells straight from the original files."""

    def __init__(self, folder: Path):
        self.folder, self.books = Path(folder), {}

    def value(self, ref: str) -> tuple[Any, str]:
        m = REF.match(ref or "")
        if not m:
            return None, f"unreadable reference “{ref}”"
        path = self.folder / m["file"]
        if path.suffix.lower() in (".csv", ".tsv"):
            return self._csv(path, m["cell"])
        if path.suffix.lower() not in (".xlsx", ".xlsm"):
            return None, "not a workbook cell"
        if path not in self.books:
            if not path.exists():
                return None, f"source file {m['file']} not found"
            self.books[path] = load_workbook(path, data_only=True, read_only=False)
        book = self.books[path]
        sheet = next((s for s in book.sheetnames if s.strip() == m["sheet"].strip()), None)
        if sheet is None:
            return None, f"sheet {m['sheet']} not in {m['file']}"
        return book[sheet][m["cell"]].value, ""


def _csv_cell(self, path: Path, cell: str) -> tuple[Any, str]:
    import csv as _csv
    from openpyxl.utils import column_index_from_string
    if not path.exists():
        return None, f"source file {path.name} not found"
    if path not in self.books:
        for encoding in ("utf-8-sig", "cp1252", "latin-1"):
            try:
                with path.open(newline="", encoding=encoding) as handle:
                    self.books[path] = list(_csv.reader(handle, delimiter="\t" if path.suffix.lower() == ".tsv" else ","))
                break
            except UnicodeDecodeError:
                continue
    col, row = re.match(r"([A-Z]+)(\d+)", cell).groups()
    grid = self.books[path]
    r, c = int(row) - 1, column_index_from_string(col) - 1
    if r >= len(grid) or c >= len(grid[r]):
        return None, ""
    return grid[r][c], ""


SourceCells._csv = _csv_cell


def _number(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, (int, float)):
        return float(v)
    text = str(v).strip().replace(",", "")
    neg = text.startswith("(") and text.endswith(")")
    try:
        x = float(text.strip("()"))
    except ValueError:
        return None
    return -x if neg else x


def numbers_in(text: str) -> list[float]:
    out = []
    for m in re.finditer(r"\(?-?\d[\d,]*\.?\d*\)?", text):
        x = _number(m.group(0))
        if x is not None and abs(x) >= 10:  # small counts and years in prose are not figures
            out.append(x)
    return out


class QualityReviewAgent(Agent):
    def _review_template(self, contract, context, made):
        if made.status not in (Status.COMPLETED, Status.PARTIAL) or "path" not in made.output:
            return AgentResult(contract.task_id, self.name, Status.BLOCKED, issues=["No working paper to review."])
        checks, problems, opened = review_template(Path(made.output["path"]), Path(context["template"]),
                                                   [Path(context["folder"]), Path(context["template"]).parent],
                                                   context["template_report"], context["data"])
        status = Status.VERIFIED if not problems else Status.REQUIRES_REVIEW
        path = Path(made.output["path"])
        wb = load_workbook(path)
        ws = wb.create_sheet("Quality review")
        ws["A1"] = "Independent quality review of the roll-forward"
        ws["A2"] = f"Result: {status.value.replace('_', ' ')} — {sum(checks.values())} checks"
        r = 4
        for k, v in sorted(checks.items()):
            ws.cell(r, 1, k); ws.cell(r, 2, v); r += 1
        r += 1
        ws.cell(r, 1, "Errors found" if problems else "No error found."); r += 1
        for text in problems:
            ws.cell(r, 1, text); r += 1
        r += 1
        if opened:
            ws.cell(r, 1, "Open for the preparer"); r += 1
            for text in opened:
                ws.cell(r, 1, text); r += 1
        ws.column_dimensions["A"].width = 120
        wb.calculation.fullCalcOnLoad = True
        wb.save(path)
        return AgentResult(contract.task_id, self.name, status,
                           f"{sum(checks.values())} checks re-performed; {len(problems)} error(s).",
                           {"checks": checks, "problems": problems, "open": opened}, issues=problems)

    name = "quality_review"
    role = "Re-performs the work from the original files and the finished working paper; never approves on trust."
    capabilities = ("source re-performance", "formula integrity", "threshold check", "driver check",
                    "reference check", "narrative figure check", "file integrity")

    def run(self, contract, context):
        issues: list[str] = []
        checks: dict[str, int] = {}

        def check(name: str, ok: bool, problem: str = "") -> None:
            checks[name] = checks.get(name, 0) + 1
            if not ok:
                issues.append(problem)

        results = context["results"]
        by_agent = {r.agent: r for r in results.values()}
        if "template_workpaper" in by_agent:
            return self._review_template(contract, context, by_agent["template_workpaper"])
        workpaper = by_agent.get("workpaper")
        source = SourceCells(Path(context["folder"]))
        if not workpaper or "path" not in workpaper.output:
            return AgentResult(contract.task_id, self.name, Status.BLOCKED, issues=["No working paper to review."])
        path = Path(workpaper.output["path"])
        try:
            wb = load_workbook(path)  # formulas, as written
        except Exception as exc:
            return AgentResult(contract.task_id, self.name, Status.REQUIRES_REVIEW,
                               issues=[f"The working paper does not open: {exc}"])
        layout = workpaper.output["layout"]

        # 1-3: figures, formulas, significance
        variance = by_agent.get(VarianceAgent.name)
        tables = {t["statement"]: t for t in (variance.output.get("tables", []) if variance else [])}
        for title, sheet in layout["variance_sheets"].items():
            check("sheet present", title in wb.sheetnames, f"Sheet {title} is missing from the working paper.")
            if title not in wb.sheetnames:
                continue
            ws = wb[title]
            table = tables.get(sheet["statement"], {})
            by_label = {r["label"]: r for r in table.get("rows", [])}
            for row in sheet["rows"]:
                n = row["row"]
                for col, key, ref in (("D", "current", row["ref_current"]), ("E", "previous", row["ref_previous"])):
                    written = _number(ws[f"{col}{n}"].value)
                    if not ref:
                        check("figure cited", written in (None, 0.0), f"{title}!{col}{n} ({row['label']}) has no source cell.")
                        continue
                    original, why = source.value(ref)
                    if why:
                        check("source readable", False, f"{title}!{col}{n}: {why}.")
                        continue
                    check("figure equals source", written is not None and _close(written, _number(original) or 0.0),
                          f"{title}!{col}{n} ({row['label']}) shows {written} but {ref} holds {original}.")
                formula = str(ws[f"F{n}"].value or "")
                check("movement formula", formula == f"=N(D{n})-N(E{n})",
                      f"{title}!F{n} ({row['label']}) does not hold the movement formula for its own row.")
                cy, py = _number(ws[f"D{n}"].value) or 0.0, _number(ws[f"E{n}"].value) or 0.0
                check("movement equals analysis", _close(cy - py, row["change"]),
                      f"{title} row {n} ({row['label']}): movement {cy - py:,.2f} but the analysis reported {row['change']:,.2f}.")
                r = by_label.get(row["label"])
                if r and table:
                    pct = None if py == 0 else abs((cy - py) / abs(py) * 100)
                    expected = abs(cy - py) >= table["threshold"] and (pct is None or pct >= table["settings"]["pct_threshold"]) \
                        and cy != py and not r["is_total"]
                    check("significance", expected == r["significant"],
                          f"{title} row {n} ({row['label']}) is marked {'significant' if r['significant'] else 'not significant'}"
                          " but the threshold says otherwise.")

        # 4: drivers add up
        investigation = by_agent.get(InvestigationAgent.name)
        for case in (investigation.output.get("cases", []) if investigation else []):
            d = case["drivers"]
            if d.get("found") and d.get("adds_up"):
                table = tables.get(case["statement"], {})
                face = next((r for r in table.get("rows", []) if r["label"] == case["line"]
                             and r["section"] == case.get("section", r["section"])), None)
                if face:
                    total = sum(i["current"] for i in d["items"])
                    # only the twelve largest drivers are kept; when more were found the full set is not here to add
                    if d.get("components", len(d["items"])) <= len(d["items"]):
                        check("drivers add up", _close(round(total, 2), round(face["current"] or 0, 2)) or
                              abs(total - (face["current"] or 0)) <= max(0.06, abs(face["current"] or 0) * 0.0005),
                              f"The breakdown given for {case['line']} adds up to {total:,.2f}, not {face['current']:,.2f}.")

        # 5: references on findings
        for r in results.values():
            for f in r.findings:
                if f.kind in ("exception", "observation"):
                    check("finding referenced", any(f.refs), f"Finding “{f.title}” ({r.agent}) has no reference.")

        # 6: narrative figures
        narrative = context.get("narrative") or ""
        if narrative:
            known = [abs(x) for x in context.get("known_figures", [])]
            for x in numbers_in(narrative):
                check("narrative figure supported", any(_close(abs(x), k) or abs(abs(x) - k) <= max(0.6, k * 0.001)
                                                        for k in known),
                      f"The written explanation quotes {x:,.2f}, which is not a figure in the evidence or the analysis.")

        # 7: upstream completeness — not an error in the work, but it is reported as open, never hidden
        open_items = [f"{r.agent} ended {r.status.value}: {r.summary or '; '.join(r.issues)}"
                      for r in results.values() if r.agent != self.name and r.status not in (Status.COMPLETED, Status.VERIFIED)]

        status = Status.VERIFIED if not issues else Status.REQUIRES_REVIEW
        ws = wb.create_sheet("Quality review")
        ws["A1"] = "Independent quality review"
        ws["A2"] = f"Result: {status.value.replace('_', ' ')}"
        ws["A4"], ws["B4"] = "Check", "Times performed"
        for i, (k, v) in enumerate(sorted(checks.items()), 5):
            ws.cell(i, 1, k); ws.cell(i, 2, v)
        start = len(checks) + 7
        ws.cell(start, 1, "Problems found" if issues else "No problem found.")
        for i, text in enumerate(issues, start + 1):
            ws.cell(i, 1, text)
        if open_items:
            at = start + len(issues) + 2
            ws.cell(at, 1, "Work not finished (open, for the auditor)")
            for i, text in enumerate(open_items, at + 1):
                ws.cell(i, 1, text)
        ws.column_dimensions["A"].width = 120
        wb["Summary"][layout["review_cell"]] = (f"{status.value.replace('_', ' ')} — {sum(checks.values())} checks, "
                                                f"{len(issues)} problem(s); see the Quality review sheet")
        wb.save(path)
        return AgentResult(contract.task_id, self.name, status,
                           f"{sum(checks.values())} checks re-performed; {len(issues)} problem(s).",
                           {"checks": checks, "problems": issues, "open": open_items}, issues=issues)


# ------------------------------------------------------------------------------- rolled-forward papers
def review_template(output: Path, template: Path, folders: list[Path], report: Any, data: Any) -> tuple[dict, list, list]:
    """Re-perform a roll-forward. (checks performed, problems, open items)."""
    from .template import Index, hmatch, model_sheet, row_label, _period
    from .xlformula import Evaluator, XLError

    checks: dict[str, int] = {}
    problems: list[str] = []
    opened: list[str] = []

    def check(name: str, ok: bool, problem: str = "") -> None:
        checks[name] = checks.get(name, 0) + 1
        if not ok:
            problems.append(problem)

    sources = [SourceCells(f) for f in folders]

    def source_value(ref: str):
        why = ""
        for s in sources:
            v, why = s.value(ref)
            if not why:
                return v, ""
        return None, why

    try:
        wb = load_workbook(output)
        values_old = load_workbook(template, data_only=True)
        formulas_old = load_workbook(template)
    except Exception as exc:
        return checks, [f"The working paper does not open: {exc}"], opened

    # 1. every figure equals its source; carried figures equal last year's working
    for x in report.filled + report.carried:
        sheet, cell = x["cell"].rsplit("!", 1)
        written = _number(wb[sheet][cell].value) if _number(x["value"]) is not None else wb[sheet][cell].value
        original, why = source_value(x["source"])
        if why:
            check("source readable", False, f"{x['cell']}: {why}.")
            continue
        expected = _number(original) if _number(x["value"]) is not None else original
        same = (written is not None and expected is not None and _close(float(written), float(expected))) \
            if isinstance(expected, float) else str(written).strip() == str(expected).strip()
        check("figure equals source", same, f"{x['cell']} ({x['label']}) shows {written}, but {x['source']} holds {original}.")

    # 1b. a refilled data sheet holds exactly this year's listing: same rows, same column totals
    for x in report.refreshed:
        table = next((t for t in data.tables if f"{t.source} › {t.name}" == x["from"]), None)
        if table is None:
            check("data sheet source", False, f"{x['sheet']}: its source listing {x['from']} could not be found again.")
            continue
        ws = wb[x["sheet"]]
        first = x["last_row_now"] - x["rows"] + 1
        for col in [c for c in table.columns if table.kinds.get(c) == "number"]:
            target = next((c for c in range(1, ws.max_column + 1)
                           if hmatch(str(ws.cell(first - 1, c).value or ""), col) >= 0.7), None)
            if target is None:
                continue
            total = sum(_number(ws.cell(r, target).value) or 0.0 for r in range(first, x["last_row_now"] + 1))
            check("data sheet equals this year's listing", _close(total, float(table.total(col))),
                  f"{x['sheet']}: column {col} adds up to {total:,.2f}, but this year's listing adds up to "
                  f"{float(table.total(col)):,.2f}.")
        below = [r for r in range(x["last_row_now"] + 1, x["last_row_was"] + 1)
                 if any(ws.cell(r, c).value not in (None, "") for c in range(1, ws.max_column + 1))]
        check("no last-year rows left in the data sheet", not below,
              f"{x['sheet']}: rows {below[:5]} still hold last year's data below this year's listing.")

    # 2. no figure of last year was carried into this year's columns without a source
    recorded = {x["cell"] for x in report.filled + report.carried}
    for ws in wb.worksheets:
        if ws.title == "Roll-forward notes":
            continue
        m = model_sheet(ws, ws)
        if not m or m.is_data_sheet or ws.title in {x["sheet"] for x in report.refreshed}:
            continue
        for col in m.columns:
            if col.period != report.new_year:
                continue
            for r in m.body:
                v = ws.cell(r, col.index + 1).value
                if _is_constant_number(v):
                    check("current-year figure has a source", f"{ws.title}!{col.letter}{r}" in recorded,
                          f"{ws.title}!{col.letter}{r} holds {v} in the {report.new_year} column with no source this year.")

    # 3. every formula of the template is still a formula, at its moved place
    def moved_row(sheet: str, row: int) -> int:
        for at, by in report.shifts.get(sheet, []):
            if row >= at:
                row += by
        return row
    for ws in formulas_old.worksheets:
        if ws.title not in wb.sheetnames:
            check("sheet kept", False, f"Sheet {ws.title} of the template is missing.")
            continue
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    now = wb[ws.title].cell(moved_row(ws.title, c.row), c.column).value
                    check("formula kept", isinstance(now, str) and now.startswith("="),
                          f"{ws.title}!{c.coordinate}: the template's formula {c.value} is no longer a formula.")

    # 4. formulas compute, and totals agree to this year's client totals
    evaluator = Evaluator(wb)
    index = Index(data)
    unread = 0
    unread_errors: list[str] = []
    blank_errors: list[str] = []
    blanks = {x["cell"] for x in report.missing}
    for ws in wb.worksheets:
        if ws.title == "Roll-forward notes":
            continue
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and c.value.startswith("="):
                    v = evaluator.safe(ws.title, c.coordinate)
                    if v is None:
                        unread += 1
                    elif isinstance(v, XLError):
                        before = _template_cached(values_old, ws.title, c.row, c.column, report.shifts)
                        if isinstance(before, str) and before.startswith("#"):
                            unread_errors.append(f"{ws.title}!{c.coordinate}")  # already an error in last year's working
                        elif _rests_on(wb, ws.title, c.coordinate, blanks):
                            blank_errors.append(f"{ws.title}!{c.coordinate}")   # waits for a figure left blank
                        else:
                            check("formula has no error", False, f"{ws.title}!{c.coordinate} gives {v.code} ({c.value}).")
                    else:
                        checks["formula computed"] = checks.get("formula computed", 0) + 1
        m = model_sheet(ws, ws)
        if not m:
            continue
        item_labels = [row_label(ws, m, r) for r in m.body]
        listing = index.table_for([l for l in item_labels if l], [c.header for c in m.columns if c.period is None])
        for r in m.body:
            label = row_label(ws, m, r)
            if not re.match(r"^\W*(?:grand\s+|sub[\s-]*)?total", label or "", re.I):
                continue
            for col in m.columns:
                cell = ws.cell(r, col.index + 1)
                if not (isinstance(cell.value, str) and cell.value.startswith("=")):
                    continue
                got = evaluator.safe(ws.title, cell.coordinate)
                if not isinstance(got, (int, float)) or isinstance(got, bool):
                    continue
                client = None
                if col.period:
                    found = index.by_period(label, "", col.period)
                    client = (found[0].value, found[0].source) if found and found[0].score >= 0.85 else None
                elif listing is not None:  # only the listing this sheet was filled from
                    cols = [x for x in listing.columns if hmatch(col.header, x) >= 0.8]
                    for tr in listing.total_rows:
                        v = _number(tr.get(cols[0])) if cols else None
                        if v is not None:
                            client = (v, f"{listing.source} › {listing.name}!row {tr['_row']}")
                            break
                if client:
                    check("total agrees to client's total", _close(float(got), float(client[0])) or
                          abs(float(got) - float(client[0])) <= 0.06,
                          f"{ws.title}!{cell.coordinate} ({label}) works out to {got:,.2f}, but the client's figure is "
                          f"{client[0]:,.2f} ({client[1]}).")
    if unread:
        opened.append(f"{unread} formula(s) use functions this check cannot work out; Excel recalculates them on opening.")
    if blank_errors:
        opened.append(f"{len(blank_errors)} formula(s) show an error only because a figure they use has no source this "
                      f"year and was left blank: {', '.join(blank_errors[:6])}.")
    if unread_errors:
        opened.append(f"{len(unread_errors)} formula(s) already showed an error in last year's working: "
                      f"{', '.join(unread_errors[:6])}.")
    for x in report.missing:
        opened.append(f"{x['cell']} ({x['label']}, {x['column']}): no figure in this year's data.")
    for x in report.not_in_data:
        opened.append(f"{x['sheet']} row {x['row']} ({x['label']}): not in this year's data.")
    for x in report.differs:
        opened.append(f"{x['cell']} ({x['label']}): last year's working shows {x['last_year_working']:,.2f}, this year's "
                      f"data shows {x['this_year_data']:,.2f} for that year.")
    if report.judgements:
        opened.append(f"{len(report.judgements)} conclusion(s), remark(s) or sign-off(s) to redo for {report.new_year}.")
    opened += report.notes
    return checks, problems, opened


def _rests_on(wb, sheet: str, cell: str, blanks: set[str], limit: int = 400) -> bool:
    """Does this formula, directly or through other formulas, use a cell left blank for a missing figure?"""
    from openpyxl.utils import get_column_letter
    from .xlformula import referenced_cells
    if not blanks:
        return False
    seen, todo = set(), [(sheet, cell)]
    while todo and len(seen) < limit:
        sh, ref = todo.pop()
        if (sh, ref) in seen or sh not in wb.sheetnames:
            continue
        seen.add((sh, ref))
        if f"{sh}!{ref}" in blanks:
            return True
        value = wb[sh][ref].value
        for s2, c1, r1, c2, r2 in referenced_cells(value, sh):
            if (c2 - c1 + 1) * (r2 - r1 + 1) > 2000:
                continue
            for r in range(r1, r2 + 1):
                for c in range(c1, c2 + 1):
                    todo.append((s2, f"{get_column_letter(c)}{r}"))
    return False


def _template_cached(values_old, sheet: str, row: int, column: int, shifts: dict) -> Any:
    """What last year's working showed in the cell that is now at (row, column)."""
    if sheet not in values_old.sheetnames:
        return None
    for at, by in reversed(shifts.get(sheet, [])):
        if row >= at + by:
            row -= by
        elif row >= at:
            return None  # an inserted row
    return values_old[sheet].cell(row, column).value


def _is_constant_number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)
