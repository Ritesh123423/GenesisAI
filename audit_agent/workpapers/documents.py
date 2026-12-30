"""Tables and invoices out of PDF pages and scans, for the same checks that spreadsheets get.

The document reader gives the text of each page. A statement printed as text ("Trade payables 412.30 366.80" under two
year headings) is put back into rows and columns, and an invoice into its parts. A line whose figures cannot be placed for
certain is named, never guessed.
"""

from __future__ import annotations

import copy
import re
from functools import partial
from typing import Any, Callable, Iterator, Sequence

from .procedures import Absent, Procedure, _date, _money, _traced
from .readers import Inputs, num

_DAY = (r"(?:\d{1,2}(?:st|nd|rd|th)?[\s./-]+[A-Za-z]{3,9}[\s.,/-]+\d{2,4}|[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?,?\s+\d{4}|\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|"
        r"(?:FY\s*)?20\d{2}\s*[-–/]\s*\d{2,4}|(?:FY\s*)?20\d{2})")
_PERIOD = re.compile(rf"(?:(?:figures\s+)?(?:as\s+(?:at|on)|(?:for\s+the\s+)?(?:year|period|quarter)\s+ended(?:\s+on)?)\s+)?{_DAY}", re.I)
_AMOUNT = r"(?:\(\s*(?:₹|Rs\.?)?\s*\d[\d,]*(?:\.\d+)?\s*\)|-?\s?(?:₹|Rs\.?)?\s?\d[\d,]*(?:\.\d+)?|[-–—]|\bnil\b)"
_UNIT = re.compile(r"\(?\s*(?:(?:all\s+)?(?:amounts?|figures)\s+(?:are\s+)?)?(?:in\s+)?(?:₹|rs\.?|inr|npr|rupees)\s*(?:in\s+)?(?:lakhs?|crores?|millions?|thousands?|'?000s?)\b.*", re.I)


def _heading(line: str) -> list[re.Match] | None:
    """The period headings of a statement in one line of text, or None when the line is something else."""
    found = list(_PERIOD.finditer(line))
    if len(found) < 2:
        return None
    left = _PERIOD.sub(" ", line[found[0].start():])
    if re.sub(r"\b(?:rs|inr|npr|in|lakhs?|crores?|millions?|audited|unaudited|restated|amounts?)\b|[^A-Za-z]", "", left, flags=re.I):
        return None  # a sentence that mentions two dates
    before = line[:found[0].start()].strip()
    return found if len(before) <= 60 and not re.search(r"\b(?:from|between|dated|and|to)\s*$", before, re.I) else None


def _value(text: str) -> float | None:
    text = re.sub(r"₹|Rs\.?|\s", "", text)
    return 0.0 if re.fullmatch(r"[-–—]|nil", text, re.I) else num(text)


class PageLines(list):
    """The rows of a statement or table read from a document; ``where`` says where each stands in it ("Page 1, line 31", "Table 2, row 4")."""

    def __init__(self, rows: Any = (), where: Any = ()) -> None:
        super().__init__(rows)
        self.where: list[str] = list(where)


# Notes of the reader that mean part of the document was never seen. A check on the rest is not a check of the document.
_NOT_SEEN = {"pdf_page_limit", "pages_not_read", "text_limit_reached", "document_limit_reached", "worksheet_limit_reached", "worksheet_truncated", "document_size_limit",
             "ocr_unavailable", "multiple_json_arrays", "low_ocr_confidence", "document_reader_error"}


def not_read(document: dict[str, Any]) -> list[str]:
    """What of a document the reader left out, or could read only with doubt, in its own words."""
    notes = [str(w.get("message") or w.get("code")) for w in document.get("warnings") or [] if isinstance(w, dict) and w.get("code") in _NOT_SEEN]
    return [f"{n[:1].lower()}{n[1:]}".rstrip(".") for n in dict.fromkeys(notes)]


def page_name(where: dict[str, Any]) -> str:
    """"Page 3", or "Slide 3" in a presentation."""
    return f"{'Slide' if str(where.get('kind') or '').startswith('slide') else 'Page'} {where['page']}" if where.get("page") else ""


Write = Callable[[Callable[[str], str]], None]


def places(document: dict[str, Any]) -> Iterator[tuple[str, str, Write]]:
    """Every line of a document: (its text, where it stands: "Page 2, line 14", "Paragraph 6", "Table 1, row 3", a way to write it anew)."""
    def line_of(section: dict[str, Any], n: int) -> Write:
        def write(change: Callable[[str], str]) -> None:
            lines = str(section.get("text") or "").splitlines()
            lines[n - 1] = change(lines[n - 1])
            section["text"] = "\n".join(lines)
        return write

    def row_of(row: dict[str, Any]) -> Write:
        def write(change: Callable[[str], str]) -> None:
            for cell in row.get("cells") or []:
                if cell.get("raw_value") not in (None, ""):
                    cell["raw_value"] = change(str(cell["raw_value"]))
        return write
    for section in document.get("sections") or []:
        at = section.get("source_location") or {}
        if at.get("kind") == "ocr_line":
            continue
        for n, line in enumerate(str(section.get("text") or "").splitlines(), 1):
            place = f"{page_name(at)}, line {n}" if at.get("page") else f"Paragraph {at['paragraph']}" if at.get("paragraph") else f"line {n}"
            yield " ".join(line.split()), place, line_of(section, n)
    for number, table in enumerate(document.get("tables") or [], 1):
        where = table.get("source_location") or {}
        for row in table.get("rows") or []:
            at = row.get("source_location") or {}
            place = f"{page_name(where) + ', ' if where.get('page') else ''}Table {where.get('table') or number}, row {at.get('row') or '?'}"
            yield " ".join(str(c.get("raw_value") or "") for c in row.get("cells") or []), place, row_of(row)


NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")


def renumbered(text: str, old: float, new: float) -> str:
    """The text with one figure in place of another, written the way the first one was ("Rs 4,25,000.00 Dr" keeps its mark and decimals)."""
    def write(m: re.Match) -> str:
        if abs((num(m.group()) or 0) - abs(old)) > 0.005:
            return m.group()
        decimals = 2 if "." in m.group() or new != int(new) else 0
        return f"{abs(new):,.{decimals}f}" if "," in m.group() or decimals else f"{abs(new):.0f}"
    return NUMBER.sub(write, text)


def put_right(name: str, document: dict[str, Any], corrected: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """A copy of the document with the auditor's own figures; the client's file stays as it is. A line that stands in the text and
    again in a table is changed in both, or the two would contradict each other."""
    mine = [c for c in corrected if c["file"] == name and c.get("place")]
    if not mine:
        return document
    document = copy.deepcopy(document)
    for one in mine:
        def words(text: str) -> list[str]:
            return re.findall(r"[^\W\d_]+", text.casefold())
        lines = list(places(document))
        said = next((text for text, place, _ in lines if place == one["place"]), None)
        for text, place, write in lines:
            if said is not None and (place == one["place"] or words(text) == words(said) and words(said)):
                old, new = float(one["old"]), float(one["new"])
                write(partial(renumbered, old=old, new=new))
    return document


def statement_grids(document: dict[str, Any]) -> tuple[list[tuple[str, list[list[Any]]]], list[str]]:
    """([(page name, rows)], lines that show fewer figures than there are periods). Row numbers are the line numbers on the page."""
    grids: list[tuple[str, list[list[Any]]]] = []
    doubtful: list[str] = []
    open_grid: dict[str, Any] | None = None
    for section in document.get("sections") or []:
        where = section.get("source_location") or {}
        if where.get("kind") == "ocr_line" or section.get("kind") in ("ocr_line", "heading"):
            continue
        page = page_name(where) or str(section.get("title") or "Text")
        lines = [" ".join(x.split()) for x in str(section.get("text") or "").splitlines()]
        begin = 0
        for n, line in enumerate(lines):
            headings = _heading(line)
            if headings:
                title = lines[begin:n]
                note = bool(re.search(r"\bnotes?\b|\bsch(?:edule)?\b", line[:headings[0].start()], re.I))
                caption = next((x for x in title if re.search(r"balance\s+sheet|profit|income|cash\s+flow|statement|schedule|note", x, re.I)), "")
                if open_grid and caption and re.sub(r"\W*\(?cont\w*\)?.*$", "", caption, flags=re.I).casefold() == open_grid["caption"].casefold() and len(headings) == open_grid["n"]:
                    begin = n + 1
                    continue  # the same statement goes on over the page
                rows = PageLines([[x] for x in lines[:n]], [f"{page}, line {i + 1}" for i in range(n + 1)])
                rows.append([re.sub(r"\s*\b(?:notes?|sch(?:edule)?)\b.*$", "", line[:headings[0].start()], flags=re.I).strip() or "Particulars", "Note" if note else None,
                             *(h.group().strip() for h in headings)])
                same = sum(name.split(" (")[0] == page for name, _ in grids)
                open_grid = {"n": len(headings), "note": note, "caption": caption, "rows": rows}
                grids.append((page if not same else f"{page} ({same + 1})", rows))
                begin = n + 1
                continue
            if open_grid is None or not line:
                if open_grid is not None:
                    open_grid["rows"].append([])
                    open_grid["rows"].where.append(f"{page}, line {n + 1}")
                continue
            open_grid["rows"].where.append(f"{page}, line {n + 1}")
            n_values = open_grid["n"]
            m = re.search(rf"^(.*?[A-Za-z)\]%].*?|total)\s+({_AMOUNT}(?:\s+{_AMOUNT}){{{n_values - 1}}})\s*$", line, re.I)
            if m:
                values = [_value(x) for x in re.findall(_AMOUNT, m.group(2), re.I)]
                label, note_no = m.group(1).strip(), None
                if open_grid["note"]:
                    tail = re.search(r"\s+(\d{1,2}(?:\s?\(?[a-z]\)?)?(?:\s*[&,]\s*\d{1,2})*)$", label)
                    if tail:
                        label, note_no = label[:tail.start()], tail.group(1)
                open_grid["rows"].append([label, note_no, *values])
                continue
            single = re.search(r"[A-Za-z)]\s+(\(?-?\d[\d,]*\.\d{2}\)?|\(?\d{1,3}(?:,\d{2,3})+\)?)\s*$", line)
            if single and len(line) <= 90:
                doubtful.append(f"{page}: “{line}”")
            open_grid["rows"].append([line])
        # text after the last figures of a page (signatures, notes) stays outside the statement
    for _, grid in grids:
        while grid and len(grid[-1]) < 3:
            grid.pop()
    return [(name, rows) for name, rows in grids if sum(len(r) >= 3 for r in rows) >= 4], doubtful


def add(data: Inputs, name: str, document: dict[str, Any]) -> list[str]:
    """Put a document's statements and tables among the inputs. Returns the lines whose figures could not be placed."""
    grids, doubtful = statement_grids(document)
    pages = {g[0].split(" (")[0] for g in grids}
    for page, rows in grids:
        data.add(name, page, rows)
    for number, table in enumerate(document.get("tables") or [], 1):
        where = page_name(table.get("source_location") or {})
        if where and where in pages:
            continue  # its page has been read as a statement
        rows = [[c.get("raw_value") for c in row.get("cells") or []] for row in table.get("rows") or []]
        if len(rows) >= 3:
            at = table.get("source_location") or {}
            called = str(at.get("sheet") or "") or (f"{where} table {number}" if where else f"Table {number}")
            first = next((x.get("row") for x in table.get("header_locations") or [] if x.get("row")), None)
            numbers = [(row.get("source_location") or {}).get("row") for row in table.get("rows") or []]
            place = "" if at.get("sheet") else f"{called}, "
            data.add(name, called, PageLines([list(table.get("headers") or []), *rows], [f"{place}row {n}" if n else f"{place}row {i + 1}" for i, n in enumerate([first, *numbers])]))
    return doubtful


# ------------------------------------------------------------------------------------------ statements: totals and ratios

def _tax(label: str) -> bool:
    return bool(re.search(r"\btax\b|\btaxation\b", label, re.I)) and not re.search(r"before|after", label, re.I)


def cast(data: Inputs, fs: Any) -> list[dict[str, Any]]:
    """Every total of a statement added up again: the total of each group, the grand totals and the profit lines."""
    out = data.casting(fs)
    tested = {(x["line"], x["period"], float(x["stated"])) for x in out}
    for period in fs.periods[:2]:
        opened: list[tuple[str, float]] = []
        grand: list[tuple[str, float]] = []
        income = running = None
        since: list[tuple[str, float]] = []

        def record(line: Any, stated: float, added: float, count: int) -> None:
            out.append({"line": line.label, "period": period, "stated": stated, "added": round(added, 2), "lines": count,
                        "agrees": abs(added - stated) <= max(0.06, abs(added) * 0.0005)})
        for line in fs.lines:
            if period not in line.values:
                continue
            value, label = float(line.values[period]), line.label
            closed = next((x for x in out if x["line"] == label and x["period"] == period and float(x["stated"]) == value), None) \
                if (label, period, value) in tested else None
            is_grand = re.fullmatch(r"\W*(?:grand\s+)?totals?\W*(?:assets|(?:equity|liabilities)\s*(?:and|&)\s*(?:liabilities|equity)|sources?\s+of\s+funds|application\s+of\s+funds)?\W*", label, re.I)
            # the balance sheet's groups
            if is_grand:
                if not closed and len(opened) >= 2:
                    record(line, line.values[period], sum(v for _, v in opened), len(opened))
                grand.append((label, line.values[period]))
                opened = []
            elif closed:
                group = re.sub(r"^\W*total\s*", "", label, flags=re.I).casefold()
                level = next((s for s, _ in reversed(opened) if group and group in s.casefold()), line.section)
                opened = [(s, v) for s, v in opened if not s.startswith(level)] + [("", value)]
            else:
                opened.append((line.section, value))
            # the profit and loss account's profit lines
            if re.search(r"^\W*(?:[ivx]+\W+)?total\s+(?:income|revenue)\b", label, re.I):
                income = value
            elif re.search(r"^\W*(?:[ivx]+\W+)?total\s+expen", label, re.I):
                running, since = (income - value if income is not None else None), []
            elif running is not None and re.search(r"\b(?:profit|loss)\b.*\b(?:before|after|for\s+the|from)\b|\btotal\s+comprehensive\s+income\b", label, re.I):
                natural = running + sum(-abs(v) if _tax(name) and v > 0 else abs(v) if _tax(name) else v for name, v in since)
                ways = [natural, running + sum(v for _, v in since), running - sum(v for _, v in since)]
                record(line, line.values[period], min(ways, key=lambda w: abs(w - value)) if min(abs(w - value) for w in ways) <= 0.06 else natural, len(since) + 1)
                running, since = value, []
            elif running is not None:
                if re.match(r"^\W*total\b", label, re.I):
                    k = next((k for k in range(1, len(since) + 1) if abs(sum(v for _, v in since[-k:]) - value) <= 0.06), 0)
                    since = since[:len(since) - k] + [(label, value)]
                else:
                    since.append((label, value))
        if len(grand) == 2 and re.search(r"asset|liabilit", " ".join(line.section + line.label for line in fs.lines), re.I):
            out.append({"line": "Total of equity and liabilities against total of assets", "period": period, "stated": grand[0][1], "added": grand[1][1], "lines": 2,
                        "agrees": abs(grand[0][1] - grand[1][1]) <= 0.06})
    return out


_COGS = r"\bcosts?\s+of\s+(?:materials?|goods|raw|sales)\b|\bpurchases?\s+of\s+(?:stock|goods|traded)|\bchanges?\s+in\s+(?:inventor|stock)|\bmaterials?\s+consumed\b"
# asked.RATIOS -> (numerator, denominator, as a percentage); names of fs_intel.RATIO_LINES
_FORMULA = {"current ratio": ("current_assets", "current_liabilities", False), "quick ratio": ("quick_assets", "current_liabilities", False),
            "debt-equity ratio": ("borrowings", "equity", False), "net profit margin": ("profit", "revenue", True), "gross profit margin": ("gross_profit", "revenue", True),
            "interest cover": ("before_interest", "finance_costs", False), "return on equity": ("profit", "equity", True)}
_SAY = {"current_assets": "current assets", "current_liabilities": "current liabilities", "quick_assets": "current assets less inventories", "borrowings": "borrowings",
        "equity": "shareholders' funds", "profit": "profit for the year", "revenue": "revenue from operations", "gross_profit": "revenue less cost of materials and goods",
        "before_interest": "profit before tax and finance costs", "finance_costs": "finance costs"}


def statement_checks(data: Inputs, wanted: list[str], doubtful: Sequence[str] = ()) -> list[Procedure]:
    """The totals of the financial statements added up again, and the ratios asked for, for both years."""
    from audit_agent.genesis import fs_intel
    if not data.statements:
        return []
    found: list[Procedure] = []
    results = [(fs, x) for fs in data.statements for x in cast(data, fs)]
    wrong = [(fs, x) for fs, x in results if not x["agrees"]]
    heading = {id(fs): {p: str(v) for p, v in _period_names(fs).items()} for fs in data.statements}
    if "totals" in wanted:
        findings = [f"{x['line']} ({heading[id(fs)].get(x['period'], x['period'])}) is shown as {_money(float(x['stated']))}, but its {x['lines']} lines add up to {_money(x['added'])}: "
                    f"{_money(abs(float(x['stated']) - x['added']))} {'too much' if float(x['stated']) > x['added'] else 'short'}."
                    if not x["line"].startswith("Total of equity") else
                    f"The balance sheet does not balance in {heading[id(fs)].get(x['period'], x['period'])}: {_money(float(x['stated']))} against {_money(x['added'])}." for fs, x in wrong]
        rows = [_traced([f"{fs.source} {fs.name}", x["line"], heading[id(fs)].get(x["period"], x["period"]), float(x["stated"]), x["added"], round(float(x["stated"]) - x["added"], 2)],
                        getattr(x["stated"], "src", "") or f"{fs.source} › {fs.name}") for fs, x in results]
        empty = [f"{fs.source} {fs.name}" for fs in data.statements if not any(s is fs for s, _ in results)]
        unable = {}
        if empty:
            shows_one = any(re.search(r"\btotals?\b", line.label, re.I) for fs in data.statements if not any(s is fs for s, _ in results) for line in fs.lines)
            unable["totals"] = f"no total could be recognised in {', '.join(empty)}" if shows_one else Absent(f"no total is shown in {', '.join(empty)}")
        elif doubtful:
            unable["totals"] = "these lines show one figure where two years are expected, so their column is not certain: " + "; ".join(list(doubtful)[:5])
        found.append(Procedure("casting", "Totals of the statements added up again", data.statements[0].source, ["Statement", "Total", "Period", "Shown", "Added up", "Difference"],
                               rows, findings, {"tested": len(results)}, [4, 5, 6], covers=() if unable else ("totals",), unable=unable, agent="Casting agent",
                               answer=f"{len(results) - len(wrong)} of {len(results)} totals agree." if wrong else "", clear=f"All {len(results)} totals agree with the lines above them."))
    ratios = [k.split(":", 1)[1] for k in wanted if k.startswith("ratio:")]
    if ratios:
        lines = [(s, fl) for s, k in fs_intel.primary_statements(data) if k in ("balance_sheet", "profit_and_loss") for fl in fs_intel.face(s, k)]
        faces = [fl for _, fl in lines]
        figure: dict[str, tuple[float, float] | None] = {}
        cells: dict[str, tuple[list[str], list[str]]] = {}  # where each figure stands, this year and last
        for key, patterns in fs_intel.RATIO_LINES.items():
            shown = fs_intel._find_figure(faces, patterns, want_sum=key == "borrowings")
            figure[key] = shown[:2] if shown else None
            cells[key] = (shown[2], shown[3]) if shown else ([], [])
        if not figure["equity"]:  # the lines under "Shareholders' funds" when no total is shown
            own = [fl for fl in faces if not fl.is_total and re.search(r"shareholders?\W|^\W*(?:share\s+capital|equity\s*$)", (fl.section or "").split(" › ")[-1], re.I)]
            own = own or [fl for fl in faces if not fl.is_total and _OWNERS_LINES.search(fl.label)]   # no such heading: the lines that are the owners' by name
            figure["equity"] = (sum(fl.current or 0 for fl in own), sum(fl.previous or 0 for fl in own)) if own else None
            cells["equity"] = ([fl.ref_current for fl in own], [fl.ref_previous for fl in own])
        cogs = [fl for fl in faces if re.search(_COGS, fl.label, re.I)]
        figure["quick_assets"] = _combined(figure["current_assets"], figure["inventories"], -1)
        figure["gross_profit"] = _combined(figure["revenue"], (sum(fl.current or 0 for fl in cogs), sum(fl.previous or 0 for fl in cogs)) if cogs else None, -1)
        figure["before_interest"] = _combined(figure["pbt"], figure["finance_costs"], 1)
        both = lambda x, y: (cells[x][0] + cells[y][0], cells[x][1] + cells[y][1])
        cells["cogs"] = ([fl.ref_current for fl in cogs], [fl.ref_previous for fl in cogs])
        cells |= {"quick_assets": both("current_assets", "inventories"), "gross_profit": both("revenue", "cogs"), "before_interest": both("pbt", "finance_costs")}
        kinds = {k: s for s, k in fs_intel.primary_statements(data) if k in ("balance_sheet", "profit_and_loss")}
        fs = next((s for s, _ in lines), data.statements[0])
        rows, answers, notes, covers, unable = [], [], [], [], {}
        for name in ratios:
            top, bottom, percent = _FORMULA[name]
            a, b = figure.get(top), figure.get(bottom)
            if not a or not b or not b[0] or not b[1]:
                missing = [_SAY[k] for k, v in ((top, a), (bottom, b)) if not v or not v[0]]
                why = f"the statements show no {' and no '.join(missing) or 'figure to divide by'}"
                unable[f"ratio:{name}"] = Absent(why) if _not_there(kinds, faces, (top, a), (bottom, b)) else why
                continue
            own_fs = kinds.get("profit_and_loss" if top in ("profit", "gross_profit", "before_interest") else "balance_sheet", fs)
            years = [heading[id(own_fs)].get(p, p) for p in (own_fs.current, own_fs.previous)]
            show = (lambda v: f"{v * 100:.2f}%") if percent else (lambda v: f"{v:.2f}")
            answers.append(f"- {name[:1].upper() + name[1:]}: " + "; ".join(f"**{show(a[i] / b[i])}** ({years[i]}: {_money(a[i])} ÷ {_money(b[i])})" for i in (0, 1))
                           + f". {_SAY[top][:1].upper() + _SAY[top][1:]} divided by {_SAY[bottom]}.")
            rows += [_traced([name, years[i], a[i], b[i], show(a[i] / b[i])], *cells[top][i], *cells[bottom][i]) for i in (0, 1)]
            covers.append(f"ratio:{name}")
            for _, x in wrong:  # the ratio on the figure as it adds up
                for i, period in enumerate((fs.current, fs.previous)):
                    if x["period"] == period and abs(float(x["stated"]) - a[i]) < 0.005:
                        notes.append(f"{name[:1].upper() + name[1:]} ({years[i]}) uses {x['line'].casefold()} as shown; on the {_money(x['added'])} its lines add up to, it is {show(x['added'] / b[i])}.")
                    elif x["period"] == period and abs(float(x["stated"]) - b[i]) < 0.005:
                        notes.append(f"{name[:1].upper() + name[1:]} ({years[i]}) uses {x['line'].casefold()} as shown; on the {_money(x['added'])} its lines add up to, it is {show(a[i] / x['added'])}.")
        found.append(Procedure("ratios", "Ratios", data.statements[0].source, ["Ratio", "Period", "Numerator", "Denominator", "Result"], rows, notes, {}, [3, 4],
                               covers=tuple(covers), unable=unable, agent="Ratio agent", answer="\n".join(answers)))
    return found


# Words that would stand on the line a figure is taken from. When none does, the business has no such figure (no borrowings, no goods sold).
_OWNERS_LINES = re.compile(r"^\W*(?:(?:equity|preference|ordinary|paid[\s-]*up|issued)\s+)*share\s+capital\b|^\W*(?:general\s+)?reserves?\s*(?:and|&)\s*surplus|^\W*other\s+equity\b|^\W*retained\s+earnings|"
                           r"^\W*(?:partner|proprietor|owner)s?\W?s?\W+(?:capital|funds?)|^\W*capital\s+(?:accounts?|funds?)\b|^\W*corpus\b", re.I)
_TRACE = {"current_assets": r"\bcurrent\s+assets\b", "current_liabilities": r"\bcurrent\s+liabilit", "quick_assets": r"\bcurrent\s+assets\b", "borrowings": r"borrow|\bloans?\b|debenture|overdraft",
          "equity": r"equity|capital|shareholder|net\s+worth|reserves", "profit": r"profit|loss|surplus|deficit", "revenue": r"revenue|sales|turnover|income",
          "gross_profit": r"\bcosts?\s+of\b|purchase|material|\bgoods\b|\bstock\b|inventor", "before_interest": r"profit|loss|surplus|deficit", "finance_costs": r"financ|interest|bank\s+charges|borrowing"}


def _not_there(kinds: dict[str, Any], faces: list[Any], *figures: tuple[str, Any]) -> bool:
    """Whether a ratio lacks a figure because the files hold no such thing, not because it could not be read."""
    for key, found in figures:
        if found and found[0] and found[1]:
            continue
        home = "profit_and_loss" if key in ("profit", "revenue", "gross_profit", "before_interest", "finance_costs") else "balance_sheet"
        lines = [fl for fl in faces if fl.kind == home]
        if home not in kinds or found or not any(re.search(_TRACE[key], f"{fl.section or ''} {fl.label}", re.I) for fl in lines):
            return True
    return False


def _combined(a: tuple[float, float] | None, b: tuple[float, float] | None, sign: int) -> tuple[float, float] | None:
    return (a[0] + sign * b[0], a[1] + sign * b[1]) if a and b else None


def _period_names(fs: Any) -> dict[str, str]:
    """The period as the statement's own heading writes it."""
    return {period: re.sub(r"\s+", " ", str(fs.headings.get(period, period))) for period in fs.periods}


# ------------------------------------------------------------------------------------------ invoices

_FIELD = r"(?:invoice|inv|bill|date|dated|gstin|gst\s*no|pan|phone|ph|mobile|email|po|p\.o|order|ref|due|challan|e-?way|irn|ack|place|state|original|duplicate|page)"
_TITLE = re.compile(r"^\W*(?:tax\s+invoice|invoice|bill\s+of\s+supply|cash\s+memo|retail\s+invoice|proforma\s+invoice|original.*|duplicate.*|gst\s+invoice|bill)\W*$", re.I)
_LAST_AMOUNT = re.compile(r"(?<![\d,])(-?\(?\d[\d,]*(?:\.\d{1,2})?\)?)[\s.]*(?:/-)?\s*$")
_DATE_IN = re.compile(r"(\d{1,2}[./-]\d{1,2}[./-]\d{2,4}|\d{1,2}(?:st|nd|rd|th)?[\s./-]*[A-Za-z]{3,9}[\s.,/-]*\d{2,4}|\d{4}-\d{2}-\d{2})")
_WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_WORDS.update({w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)})
_WORDS["fourty"] = 40
_SCALE = {"hundred": 100, "thousand": 1000, "lakh": 100000, "lakhs": 100000, "lac": 100000, "lacs": 100000, "crore": 10000000, "crores": 10000000, "million": 1000000}


def amount_in_words(line: str) -> float | None:
    """1,02,852 from "Rupees One Lakh Two Thousand Eight Hundred Fifty Two Only"; None when a word cannot be read."""
    text = re.sub(r"\b(?:rupees|rs|inr|npr|only|and|total|amount|in|words|chargeable)\b|[^a-z ]", " ", line.casefold())
    text = re.split(r"\bpaisa\b|\bpaise\b", text)[0]
    total = part = 0
    seen = False
    for word in text.split():
        if word in _WORDS:
            part, seen = part + _WORDS[word], True
        elif word == "hundred":
            part = max(part, 1) * 100
        elif word in _SCALE:
            total, part = total + max(part, 1) * _SCALE[word], 0
        else:
            return None
    return float(total + part) if seen else None


def _lines(document: dict[str, Any]) -> list[str]:
    out = []
    for section in document.get("sections") or []:
        if (section.get("source_location") or {}).get("kind") != "ocr_line":
            out += [" ".join(x.split()) for x in str(section.get("text") or "").splitlines()]
    return [x for x in out if x]


def _scanned(document: dict[str, Any]) -> bool:
    return any((s.get("source_location") or {}).get("kind") == "ocr_line" for s in document.get("sections") or [])


def is_invoice(document: dict[str, Any]) -> bool:
    text = " ".join(_lines(document))[:6000]
    return bool(re.search(r"\b(?:tax\s+)?invoice\b|\bbill\s+(?:no|of\s+supply)|\bcash\s+memo\b", text, re.I)) and bool(re.search(r"\btotal\b|\bamount\b", text, re.I)) \
        and not re.search(r"\bagreement\b.{0,40}\bbetween\b|\bpurchase\s+register\b|\bwhereas\b", text, re.I)


def _last_amount(line: str) -> float | None:
    m = _LAST_AMOUNT.search(line)
    return num(m.group(1)) if m else None


def read_invoice(document: dict[str, Any]) -> dict[str, Any]:
    """The parts of one invoice as printed: supplier, number, date, items, taxes, total."""
    lines = _lines(document)
    # The reader of scans takes a colon for a thin letter or a 1 at times: "Date 1 14-02-2026". Only where it stands alone in the
    # colon's place, and what follows can be nothing but a whole date or a number with letters in it.
    misread = r"\s+[1Il|!;]\s+" if _scanned(document) else r"(?!)"
    out: dict[str, Any] = {"items": [], "taxes": [], "others": [], "untested": []}
    to = next((i for i, x in enumerate(lines) if re.match(r"^\W*(?:bill(?:ed)?\s+to|buyer|consignee|ship(?:ped)?\s+to|customer|sold\s+to|to\b|m/s)", x, re.I)), len(lines))
    for line in lines[:max(to, 1)]:  # the supplier's name stands above its address and above the buyer
        if _TITLE.match(line):
            continue
        name = re.split(rf"\s+(?={_FIELD}\b[\w\s.]*[:=#.])|\s{{2,}}", line, flags=re.I)[0].strip(" :-|,")
        if re.match(rf"^\W*{_FIELD}\b\W", name + " ", re.I) or len(re.findall(r"[A-Za-z]{2,}", name)) < 1 or re.search(r"\b\d{6}\b", name):
            continue
        out["supplier"] = name
        break
    signed = next((m.group(1).strip(" .,") for x in reversed(lines) if (m := re.match(r"^\W*for\s+(?:m/s\.?\s+)?([A-Z][^:]{3,80})$", x, re.I))), None)
    if signed and not re.search(r"behalf|authori[sz]ed|signat", signed, re.I):
        def key(name: str) -> set[str]:
            return set(re.findall(r"[a-z]{3,}", name.casefold())) - {"and", "the", "ltd", "limited", "pvt", "private"}
        out["signed_by"] = signed
        if "supplier" not in out or not key(signed) & key(out["supplier"]):
            out["supplier"], out["header_name"] = signed, out.get("supplier")
    for line in lines:
        if "number" not in out:
            m = re.search(rf"\b(?:invoice|inv|bill)\s*(?:no|number|num|#)(?![a-z])(?:\.*{misread}(?=[\w/-]*[A-Za-z])(?=[\w/-]*\d)|[\s.:=#-]*)" r"([A-Za-z0-9][\w/-]*\d[\w/-]*|\d+)", line, re.I)
            if m:
                out["number"] = m.group(1)
        if "date" not in out:
            for m in re.finditer(r"\b(due\s+|order\s+|po\s+|p\.o\.\s*|challan\s+|supply\s+|ack\s+)?(?:invoice\s+|bill\s+|inv\.?\s+)?dated?\b" rf"(?:{misread}(?=\d\d)|[\s.:=-]*)" + _DATE_IN.pattern, line, re.I):
                if not m.group(1) and _date(m.group(2)):
                    out["date"] = _date(m.group(2))
                    break
    counted = next((i for i, x in enumerate(lines) if re.search(r"\b(?:qty|quantity)\b", x, re.I) and re.search(r"\b(?:amount|value|total)\b", x, re.I)), None)
    header = counted if counted is not None else next((i for i, x in enumerate(lines) if re.search(r"\b(?:description|particulars|details|item|service)s?\b.*\b(?:amount|value|total)\b", x, re.I)
                                                       and not re.search(r"\d", x)), None)
    out["tax_named"] = any(re.search(r"\b[csiu]?gst\b|\bvat\b|\btax\s*(?:@|\d)", re.sub(r"\bgst\s*(?:in|no|reg\w*)\b", " ", x, flags=re.I), re.I) for x in lines)
    plain = header is not None and bool(re.search(r"\b(?:qty|quantity)\b\W*(?:\w{2,5}\W+)?(?:unit\s+)?(?:rate|price)\b(?:\s*\([^)]*\))?\W*(?:taxable\s+)?(?:amount|value|total)\W*(?:\([^)]*\))?\W*$", lines[header], re.I))
    foot = False
    for i, line in enumerate(lines):
        if header is None or i <= header:
            if header is not None:
                continue
        value = _last_amount(line)
        tax = re.search(r"\b(cgst|sgst|utgst|igst|gst|cess|vat)\b[^\d%]*(\d{1,2}(?:\.\d{1,2})?)?\s*%?", line, re.I)
        if re.search(r"\b(?:rupees|only)\b", line, re.I) and re.search(r"\b(?:hundred|thousand|lakhs?|lacs?|crores?)\b", line, re.I):
            out["words"] = amount_in_words(line)
        elif value is None or re.search(r"\bgstin\b|\ba/?c\b|\bifsc\b|\bpan\b|\bphone\b", line, re.I):
            continue
        elif tax and not re.match(r"^\W*\d+\s+\w", line) and not re.search(r"total", line, re.I):
            foot = True
            rate = float(tax.group(2)) if tax.group(2) and "%" in line else None
            out["taxes"].append((tax.group(1).upper(), rate, value))
        elif re.search(r"\btaxable\b|\bsub[\s-]*total\b|\btotal\s+before\s+tax\b|\bbasic\s+(?:value|amount)\b|\bassessable\b", line, re.I):
            foot, out["taxable"] = True, value
        elif re.search(r"\bround(?:ed|ing)?\s*[-]?\s*(?:off)?\b", line, re.I):
            out["others"].append(("Rounding", value))
        elif re.search(r"\b(?:grand\s+total|invoice\s+(?:total|value|amount)|total\s+(?:invoice|amount|payable|value)|net\s+(?:amount|payable|total)|amount\s+(?:payable|due)|total)\b", line, re.I) \
                and not re.search(r"total\s+(?:tax|gst|qty|quantity)", line, re.I):
            out["total"], out["total_line"], foot = value, line, True
        elif foot and "total" not in out and re.search(r"[A-Za-z]{3,}", line):
            out["others"].append((re.sub(r"[\d,.\s()-]+$", "", line).strip(), -abs(value) if re.search(r"discount|less|rebate", line, re.I) else value))
        elif header is not None and not foot:
            plainly = re.sub(r"(?<=\d)\.(?=\s|$)", "", line)
            tokens = list(re.finditer(r"(?<![\w/-])\d[\d,]*(?:\.\d+)?(?![\w/-])", plainly))
            figures = [num(t.group()) for t in tokens]
            if counted is None and re.search(r"[A-Za-z]{3,}", line):
                out["items"].append((re.sub(r"^\W*\d+\W+", "", _LAST_AMOUNT.sub("", line)).strip(" ~|"), None, None, value))
            elif len(figures) >= 3 and re.search(r"[A-Za-z]{3,}", line):
                name = re.sub(r"^\W*\d+\W+", "", plainly[:tokens[-3].start()]).strip(" ~|")
                out["items"].append((re.sub(r"\s+\d{4,8}$", "", name), figures[-3], figures[-2], figures[-1]))
            elif re.search(r"[A-Za-z]{3,}", line):
                out["untested"].append(line)
    out["plain_items"] = plain
    return out


def invoice_checks(name: str, document: dict[str, Any], wanted: list[str]) -> list[Procedure]:
    """The parts of an invoice that were asked for, and its arithmetic worked out again."""
    x = read_invoice(document)
    scanned = _scanned(document)
    rows, findings, covers, unable, says = [], [], [], {}, []
    for piece, label, value in (("supplier", "Supplier", x.get("supplier")), ("document_number", "Invoice number", x.get("number")),
                                ("document_date", "Invoice date", f"{x['date']:%d-%m-%Y}" if x.get("date") else None),
                                ("document_total", "Total shown", _money(x["total"]) if x.get("total") is not None else None)):
        if piece in wanted:
            if value:
                covers.append(piece)
                says.append(f"- {label}: **{value}**")
                rows.append([label, value, None, None])
            else:
                unable[piece] = f"it could not be read in {name}"
    if x.get("header_name") and "supplier" in wanted:
        findings.append(f"The top of the invoice says “{x['header_name']}”, but it is signed for “{x['signed_by']}”.")
    if "invoice_arithmetic" in wanted:
        def near(a: float, b: float) -> bool:
            return abs(a - b) <= 1.0
        items, taxable, total = x["items"], x.get("taxable"), x.get("total")
        agreed = []

        def test(what: str, shown: float, right: float, how: str) -> None:
            rows.append([what, shown, round(right, 2), round(shown - right, 2)])
            if near(shown, right):
                agreed.append(what)
            else:
                findings.append(f"{what} is shown as {_money(shown)}, but {how} is {_money(right)}: {_money(abs(shown - right))} {'too much' if shown > right else 'short'}.")
        priced = [i for i in items if i[1] is not None]
        if priced and (x["plain_items"] or all(near(i[1] * i[2], i[3]) for i in priced)):
            for item, quantity, price, amount in priced:
                test(f"“{item}”", amount, quantity * price, f"{quantity:g} × {_money(price)}")
        if taxable is None and items and not x["untested"]:
            taxable = sum(i[3] for i in items)
        elif taxable is not None and items and not x["untested"]:
            test("The taxable value", taxable, sum(i[3] for i in items), f"the sum of the {len(items)} item(s)")
        base = (taxable or 0) + sum(v for n, v in x["others"] if n != "Rounding" and re.search(r"freight|packing|transport|insurance|loading|discount", n, re.I))
        for tax, rate, amount in x["taxes"]:
            if rate is not None and taxable is not None:
                right = taxable * rate / 100
                right = right if near(amount, right) or not near(amount, base * rate / 100) else base * rate / 100
                test(f"{tax} at {rate:g}%", amount, right, f"{rate:g}% of {_money(taxable)}")
        if total is not None and taxable is not None:
            adds = taxable + sum(a for _, _, a in x["taxes"]) + sum(v for _, v in x["others"])
            test("The total", total, adds, ("taxable value plus tax" if x["taxes"] else "the sum of the items") + (" and other charges" if x["others"] else ""))
        if x.get("words") is not None and total is not None and not near(x["words"], total):
            findings.append(f"The amount in words is {_money(x['words'])}, but the total in figures is {_money(total)}.")
        if not x["taxes"] and not x["tax_named"]:
            findings.append("No tax is shown on this invoice.")
        if total is None or taxable is None or not x["taxes"] and x["tax_named"]:
            unable["invoice_arithmetic"] = "the " + ", ".join(w for w, v in (("taxable value", taxable), ("tax lines", x["taxes"] or (None if x["tax_named"] else [])), ("total", total)) if v is None) + f" could not be read in {name}"
        elif any(rate is None for _, rate, _ in x["taxes"]):
            unable["invoice_arithmetic"] = f"no rate could be read for {', '.join(t for t, r, _ in x['taxes'] if r is None)} in {name}"
        else:
            covers.append("invoice_arithmetic")
            if agreed and findings:
                says.append(f"- Right: {', '.join(w[:1].lower() + w[1:] if w.startswith('The') else w for w in agreed)}.")
    if not covers and not unable:
        return []
    basis = "Read from a scan, so compare the figures with the picture before relying on them" + (
        "; the amount in words agrees with the total as read" if x.get("words") is not None and x.get("words") == x.get("total") else "") + "." if scanned else ""
    title = f"Invoice {x['number']}" if x.get("number") else f"Invoice in {name}"
    return [Procedure("invoice", title, name, ["Part", "Shown", "Worked out", "Difference"], rows, findings, {}, [2, 3, 4], covers=tuple(covers), unable=unable, basis=basis,
                      agent="Invoice agent", answer="\n".join(says), clear="The tax and the total are calculated correctly." if "invoice_arithmetic" in covers else "")]

