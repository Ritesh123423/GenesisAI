"""Make a working paper for any request: the local model writes a program, the checker tests the result.

1. The input files are read as statements and tables (readers.py) and described to the model.
2. The model writes a short Python program that builds the working paper with the helpers in wp.py.
3. The program runs in a macOS sandbox on copies of the files: no network, no access to anything under
   /Users except Python itself, and it can write only inside its own temporary folder.
4. The working paper is checked against the input files (checker.py). Every problem goes back to the
   model with the right figure and where it comes from, and the model writes the program again.

Everything runs on this computer. Nothing is sent anywhere.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from openpyxl import load_workbook

from .checker import check as verify, figures as workpaper_figures
from .readers import Inputs, inputs, words

HERE = Path(__file__).resolve().parent
# Coding models, best first. The best one that fits in the memory free at the time is used, so the Mac never has
# to swap (which is what freezes a 16 GB laptop). GENESIS_WORKPAPER_MODEL names one model to use instead.
CODERS = [m.strip() for m in os.environ.get("GENESIS_WORKPAPER_MODELS", "qwen2.5-coder:14b,qwen2.5-coder:7b").split(",")]
MODEL = os.environ.get("GENESIS_WORKPAPER_MODEL", CODERS[0])
RESERVE_GB = float(os.environ.get("GENESIS_MEMORY_RESERVE_GB", "3.0"))  # left free for macOS, the browser and the chat model
OLLAMA = os.environ.get("GENESIS_OLLAMA_URL", "http://127.0.0.1:11434")
ATTEMPTS = 5
MAX_SECONDS = int(os.environ.get("GENESIS_WORKPAPER_SECONDS", 720))
RUN_SECONDS = 180
ASK_SECONDS = int(os.environ.get("GENESIS_ASK_SECONDS", 420))
DESCRIBE_CHARS = 6000
CONTEXT = int(os.environ.get("GENESIS_WORKPAPER_CONTEXT", "12288"))  # small enough for a 14B model to stay on a 16 GB Mac's GPU
SPREADSHEETS = (".xlsx", ".xlsm")
DEBUG = Path(os.environ["GENESIS_WORKPAPER_DEBUG"]) if os.environ.get("GENESIS_WORKPAPER_DEBUG") else None

SYSTEM = """You are an experienced auditor who writes Python to produce working papers from client files.
Reply with one Python code block and nothing else.
{guide}
Rules:
- Do exactly what the request asks, in the order it asks. Do not add sheets, sections or commentary that were not asked for.
- Take every figure from the inputs through the helpers. Never type a figure and never invent data.
- Use only names that INPUTS or ROWS show: statements, lines, listings, columns, sheets and column letters.
  Information that is not in a statement or listing (an ageing, a breakdown, a movement) is usually in a note or
  schedule: ROWS shows where, with each value's column letter and the header row that says which year a column is.
- When something the request asks for is not in the files, write one line saying so in that part; do not make it up.
- Mind the units, and say the unit in each table's heading.
- Totals, differences and percentages are Excel formulas referring to the cells; within a row write "=C{{r}}-B{{r}}".
- When the request asks to analyse a statement, add a sheet with b.statement_analysis(...) for it.
- When the request asks for discrepancies, differences or checks, add a part with b.crosschecks(...).
- Use report(...) for the key figures and check(...) for each tie-out you would expect to hold. Save with b.save()."""


_GENERIC = set("""analyse analyze analysis give me make prepare create workpaper workpapers working paper papers along with
everything please pls plz kindly and the a an of for find all discrepancy discrepancies difference differences check checks
verify data client fs financial statement statements balance sheet pl p l profit loss bs it this is my then also do
proper full complete detailed show tell want need report schedule table excel file files can could would will shall
you your i we us our they them he she that these those given giving send sent here there now just so to on in at by from
as be been am are was were has have had may might must should what which how why when where who whom whose yes no ok
okay hi hello thanks thank sir madam""".split())


def _area_lines(request: str, data: Inputs) -> list:
    """The statement lines the request names ("trade receivable" -> the Trade receivables line)."""
    said = {re.sub(r"ie$", "y", w) for w in words(request)}
    found = []
    for fs in data.statements[:4]:
        for line in fs.lines:
            need = {re.sub(r"ie$", "y", w) for w in words(line.label)} - {"total"}
            if need and need <= said and not re.match(r"\W*total\b", line.label, re.I) and not need <= _GENERIC:
                found.append((fs, line))
    return found[:6]


def _relevant(request: str, data: Inputs, limit: int = 6000) -> tuple[str, list[dict]]:
    """Rows from any sheet that relate to the request, and the cross-checks of the lines it names."""
    areas = _area_lines(request, data)
    named = {w for _, line in areas for w in words(line.label)}
    extra = [w for w in words(request) if w not in _GENERIC and w not in named and len(w) > 2]
    rows, checks = [], []
    for fs, line in areas:
        try:
            found = [dict(x, line=line.label) for x in data.crosscheck(line, fs.name)]
        except (KeyError, StopIteration):
            found = []
        checks += found
        # The note or schedule of the line: the table around each place that holds its figures.
        for x in found:
            if x["agrees"] and x["period"] == fs.current:
                sheet, cell = x["found"].src.rsplit(" › ", 1)[-1].rsplit("!", 1)
                n = int(re.sub(r"\D", "", cell))
                rows += data.rows(sheet, max(1, n - 14), n + 2)
        rows += [r for e in extra for r in data.search(f"{e} {line.label}", follow=12, limit=30)]
        if not found:
            rows += data.search(line.label, follow=8, limit=24)
    if not areas:
        rows += [r for e in extra for r in data.search(e, follow=12, limit=30)]
    text, seen = [], set()
    for r in rows:
        key = (r.source, r.sheet, r.number)
        if key in seen:
            continue
        seen.add(key)
        text.append(repr(r))
        if sum(len(t) + 1 for t in text) > limit:
            break
    return "\n".join(text), checks


def _parts_asked(request: str, data: Inputs) -> list[str]:
    """A checklist of what the request asks for, so a long request is not half done."""
    parts = []
    if re.search(r"analy[sz]|review|trend|compar|scrutin", request, re.I):
        for words_, name in ((r"balance\s*sheet|\bbs\b|financial\s+position", "balance sheet"),
                             (r"profit\s*(?:and|&)?\s*loss|\bp\s*&\s*l\b|\bpl\b|\bpnl\b", "profit and loss")):
            if re.search(words_, request, re.I):
                try:
                    fs = data.statement(name)
                    parts.append(f'A sheet analysing the whole {name}: b.statement_analysis(data.statement("{fs.name.strip()}"))')
                except KeyError:
                    pass
    for fs, line in _area_lines(request, data):
        extra = [w for w in re.findall(r"[a-z]+", request.lower()) if w not in _GENERIC and w not in words(line.label)
                 and len(w) > 2 and w not in {"along", "everything"}]
        parts.append(f'A working paper for "{line.label}"' + (f" with: {', '.join(dict.fromkeys(extra))}" if extra else ""))
    if re.search(r"discrepan|differen|mismatch|\btie|verif|cross|check|everything", request, re.I) and data.statements:
        parts.append("A part listing the cross-checks: b.crosschecks(data.crosscheck(...)) for the line(s) named")
    from .procedures import relevant
    found = relevant(data.procedures(), data, request)
    if not data.statements:
        covered = {p.source for p in found}
        parts += _listing_parts(data, skip=covered)
    return parts


_BAND = re.compile(r"\d+\s*(?:-|to|–)\s*\d+\s*(?:days?|months?|years?|yrs?)|(?:more|less|over|above|under|beyond)\s+th[ae]n\s+\d+|"
                   r"\b(?:not\s+due|>\s*\d+|<\s*\d+)\b", re.I)


def _listing_parts(data: Inputs, skip: set = frozenset()) -> list[str]:
    """What a working paper on listings is made of, read from the listings themselves (no statements are given).
    Listings a procedure already covers (``skip``) need only what the procedure does not show."""
    parts: list[str] = []
    # The listing that carries the balance split by bands (an ageing) if any, else the one with most figures.
    main = max(data.tables, key=lambda t: (sum(1 for c in t.columns if _BAND.search(c)),
                                           sum(1 for c in t.columns if t.kinds[c] == "number"), len(t.records)), default=None)
    if not main:
        return parts
    numbers = [c for c in main.columns if main.kinds[c] == "number"]
    bands = [c for c in main.columns if _BAND.search(c)]
    balance = next((c for c in numbers if c not in bands and re.search(r"net|balance|total|outstanding|amount|due", c, re.I)),
                   next((c for c in numbers if c not in bands), None))
    if main.name in skip:
        pass  # the procedure shows the balance, its split and the largest items
    else:
        if balance:
            parts.append(f'The balance: total of "{balance}" in listing "{main.name}" (t.total)')
        if bands:
            parts.append(f'The split of the balance by {", ".join(repr(b) for b in bands)} (each t.total), added up and '
                         f'checked against "{balance}"')
        if balance:
            parts.append(f'The largest balances: t.largest("{balance}", 10)')
    groupings = [c for c in main.columns if main.kinds[c] == "text" and c != main.key
                 and 1 < len({str(r[c]) for r in main.records}) <= max(2, len(main.records) // 3)]
    if groupings and balance:
        parts.append(f'The balance by "{groupings[0]}": t.group("{groupings[0]}", "{balance}")')
    if balance:
        whole = float(main.total(balance))
        for other in data.tables:
            if other is main:
                continue
            same = next((c for c in other.columns if other.kinds[c] == "number" and abs(float(other.total(c)) - whole)
                         <= max(1.0, abs(whole) * 1e-6)), None)
            if same:
                parts.append(f'Agreement of "{main.name}" with "{other.name}": check(...) of t.total("{balance}") against '
                             f'data.table("{other.name}").total("{same}")')
                break
    return parts


@dataclass
class Outcome:
    path: Path | None = None
    faults: list[str] = field(default_factory=list)
    confirmed: list[str] = field(default_factory=list)
    figures: list[dict] = field(default_factory=list)
    sheets: list[str] = field(default_factory=list)
    sections: list[str] = field(default_factory=list)
    analysis: list[str] = field(default_factory=list)
    model: str = ""
    crosschecks: list[dict] = field(default_factory=list)
    procedures: list = field(default_factory=list)   # what the engine performed itself, with what each found
    data: Any = None                                 # the inputs the procedures were performed on
    placed: dict = field(default_factory=dict)       # (sheet, row) of the workbook -> (procedure, its row, its headings)
    casting: list[dict] = field(default_factory=list)
    unused: list[str] = field(default_factory=list)  # attached files that none of the checks could use
    attempts: int = 0
    seconds: float = 0.0
    error: str = ""


def _sizes() -> dict[str, float]:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=5) as response:
            return {m["name"]: m.get("size", 0) / 1e9 for m in json.load(response).get("models", [])}
    except (OSError, ValueError):
        return {}


def _total_gb() -> float:
    try:
        return int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                  timeout=5).stdout.strip()) / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


SHARE_OF_RAM = float(os.environ.get("GENESIS_MODEL_SHARE_OF_RAM", "0.6"))  # the most of the Mac's memory a model may hold


def _free_gb() -> float:
    """Memory macOS can give a new program without swapping: its own "memory free percentage" of the total."""
    try:
        level = int(subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_level"], capture_output=True,
                                   text=True, timeout=5).stdout.strip())
        total = int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                   timeout=5).stdout.strip())
        return total * level / 100 / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def _need_gb(size: float) -> float:
    """The model's weights plus what running it takes (its window, the GPU's buffers, the program's copies of the
    workbook). Measured on a 16 GB M4 with a 12,288-token window: the 9.0 GB model held 11 GB once loaded."""
    return size * (1.0 + 0.22 * CONTEXT / 12288) + 0.3


def choose_model() -> tuple[str, str]:
    """(model, "") for the best installed coding model that fits in free memory, or ("", why none can be used now).
    Models already loaded are released first, so their memory counts as free."""
    sizes = _sizes()
    candidates = [MODEL] if os.environ.get("GENESIS_WORKPAPER_MODEL") else [m for m in CODERS if m in sizes]
    if not candidates:
        return "", f"No coding model is installed (run: ollama pull {CODERS[-1]})."
    total, loaded = _total_gb(), _loaded()
    ready = next((m for m in candidates if not total or _need_gb(sizes.get(m, 9.0)) <= SHARE_OF_RAM * total), None)
    if ready in loaded:  # already in memory from the step before: unloading and loading it again gains nothing
        _only(ready)
        if _free_gb() >= RESERVE_GB:
            return ready, ""
    _only(None)
    free = _free_gb()
    for _ in range(12 if loaded else 0):  # macOS takes a few seconds to hand back what a model held
        time.sleep(0.5)
        again = _free_gb()
        if again <= free + 0.1 and again - _need_gb(sizes.get(ready or candidates[-1], 9.0)) >= RESERVE_GB:
            break
        free = max(free, again)
    for model in candidates:
        need = _need_gb(sizes.get(model, 9.0))
        if total and need > SHARE_OF_RAM * total:
            continue  # it would leave macOS and your apps too little even when nothing else is open
        if free - need >= RESERVE_GB:
            return model, ""
    smallest = candidates[-1]
    return "", (f"Your Mac has about {free:.1f} GB of memory free, and the working paper needs about "
                f"{_need_gb(sizes.get(smallest, 9.0)) + RESERVE_GB:.1f} GB to run without slowing the Mac down. "
                "Close some apps or browser tabs and send the request again.")


def available() -> str:
    """An empty string when working papers can be made here, otherwise the reason they cannot."""
    if sys.platform != "darwin" or not Path("/usr/bin/sandbox-exec").exists():
        return "Working papers written by the model need the macOS sandbox, which this computer does not have."
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=5) as response:
            names = {m.get("name") for m in json.load(response).get("models", [])}
    except OSError:
        return "Ollama is not running, so the local model cannot be used."
    if not any(m in names for m in CODERS + [MODEL]):
        return f"No coding model is installed (run: ollama pull {CODERS[-1]})."
    return ""


def _installed() -> set[str]:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/tags", timeout=5) as response:
            return {m.get("name") for m in json.load(response).get("models", [])}
    except OSError:
        return set()


def _unload(model: str) -> None:
    """Free a model's memory, so the next one fits on a 16 GB Mac without spilling onto the CPU."""
    try:
        request = urllib.request.Request(f"{OLLAMA}/api/generate", json.dumps({"model": model, "keep_alive": 0}).encode(),
                                         {"Content-Type": "application/json"})
        urllib.request.urlopen(request, timeout=30).read()
    except OSError:
        pass


def _loaded() -> list[str]:
    try:
        with urllib.request.urlopen(f"{OLLAMA}/api/ps", timeout=5) as response:
            return [m["name"] for m in json.load(response).get("models", [])]
    except (OSError, ValueError):
        return []


def _only(model: str | None) -> None:
    """Keep at most one model in memory: on a 16 GB Mac two large ones push everything else into swap,
    which is what makes the laptop freeze and heat up."""
    for name in _loaded():
        if name != model:
            _unload(name)


def _ask(messages: list[dict[str, str]], model: str | None = None, context: int | None = None) -> str:
    model = model or MODEL
    body = {"model": model, "stream": False, "messages": messages, "keep_alive": "3m",
            "options": {"num_ctx": context or CONTEXT, "temperature": 0.1, "num_predict": 4096}}
    if model.startswith("qwen3"):
        body["think"] = False  # only thinking models accept this switch
    request = urllib.request.Request(f"{OLLAMA}/api/chat", json.dumps(body).encode(), {"Content-Type": "application/json"})
    # a reply of 4,096 tokens takes about four minutes on the 7B model; much longer means the Mac is busy elsewhere
    with urllib.request.urlopen(request, timeout=ASK_SECONDS) as response:
        return json.load(response)["message"]["content"]


def _step_back() -> None:
    """Below the apps you are using. A process already at the lowest priority stays there."""
    try:
        os.nice(10)
    except OSError:
        pass


def _sandboxed(code: str, folder: Path) -> tuple[bool, str]:
    # Python's isolated mode leaves the program's own folder off the import path, so wp.py is added back here.
    (folder / "task.py").write_text("import sys\nsys.path.insert(0, '.')\n" + code, encoding="utf-8")
    quote = lambda p: json.dumps(str(p))
    python_home = Path(sys.prefix)
    rules = f"""(version 1)
(allow default)
(deny network*)
(deny mach-lookup)
(deny appleevent-send)
(deny file-write*)
(allow file-write* (subpath {quote(folder)}) (literal "/dev/null"))
(deny file-read-data (subpath "/Users") (subpath "/Volumes"))
(allow file-read-data (subpath {quote(python_home)}) (subpath {quote(folder)}))"""
    try:
        done = subprocess.run(["/usr/bin/sandbox-exec", "-p", rules, sys.executable, "-I", "-B", "task.py"],
                              cwd=folder, env={"PATH": "/usr/bin:/bin", "TMPDIR": str(folder)},
                              capture_output=True, text=True, timeout=RUN_SECONDS,
                              preexec_fn=_step_back)
    except subprocess.TimeoutExpired:
        return False, f"The program ran for more than {RUN_SECONDS} seconds."
    return done.returncode == 0, (done.stdout if done.returncode == 0 else done.stderr)[-3000:]


def _add_procedures(path: Path | None, found: list, data: Inputs, placed: dict | None = None) -> Path:
    """Write the procedures that fit the files as the first sheet of the working paper (a new one when ``path`` is
    None). The engine performs and writes them, so they never depend on the model getting them right."""
    from .wp import Book
    if path is not None and path.exists():
        b = Book.open(str(path))
        joined = "\n".join(str(c.value) for sh in b.book for row in sh.iter_rows() for c in row if isinstance(c.value, str))
        found = [p for p in found if p.title not in joined]
    else:
        b, path = Book(), path or Path(tempfile.mkdtemp(prefix="workpaper_")) / "workpaper.xlsx"
    if found:
        write_procedures(b, found, data, placed)
    b.save(str(path))
    return path


def write_procedures(b: Any, found: list, data: Inputs, placed: dict | None = None) -> None:
    """The sheet "Procedures" as the first of the workbook ``b`` (wp.Book); ``placed`` notes where each row went."""
    b.new_sheet("Procedures", ["K G Somani & Co LLP", "Chartered Accountants", data.client, data.period,
                               "Audit procedures performed on the files provided"], first=True)
    for p in found:
        first, _ = b.procedure(p)
        if placed is not None:
            placed.update({(b.sheet.title, first + n): (p, row, p.columns) for n, row in enumerate(p.rows)})
    b.sign_off()
    b.book.active = 0


def _basic_faults(result: Path) -> list[str]:
    if not result.exists():
        return ["The program did not save output/workpaper.xlsx (call b.save() at the end)."]
    found = []
    for sheet in load_workbook(result):
        values = [c.value for row in sheet.iter_rows() for c in row if c.value not in (None, "")]
        if len(values) < 3:
            found.append(f'Sheet "{sheet.title}" is almost empty.')
    return found


def _layout(path: Path) -> tuple[list[str], list[str]]:
    book = load_workbook(path)
    sections = []
    for sheet in book:
        for row in sheet.iter_rows():
            filled = [c.value for c in row if c.value not in (None, "")]
            if len(filled) == 1 and isinstance(filled[0], str) and row[0].font and row[0].font.bold and row[0].row > 4:
                sections.append(filled[0])
    return book.sheetnames, sections


def _raw_view(path: Path, sheets: list[str]) -> str:
    book = load_workbook(path, data_only=True, read_only=True)
    out = []
    for name in sheets:
        out.append(f'SHEET "{name}" of {path.name} (first rows):')
        for n, row in enumerate(book[name].iter_rows(max_row=25, values_only=True), 1):
            cells = [str(v)[:30] for v in row[:12] if v not in (None, "")]
            if cells:
                out.append(f"  {n}: " + " | ".join(cells))
    return "\n".join(out)


def make(request: str, files: list[tuple[Path, str]], house_format: str | None = None,
         log: Callable[[str], None] = print, cancelled: Callable[[], bool] = lambda: False) -> Outcome:
    """``files`` are (path, name to show) pairs. Returns the best working paper and what the checks found."""
    from . import wp

    started_all = time.time()
    outcome = Outcome()
    house_format = (HERE / "house_format.md").read_text(encoding="utf-8") if house_format is None else house_format
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve()
        (folder / "inputs").mkdir()
        (folder / "output").mkdir()
        for path, name in files:
            safe = re.sub(r"[^\w.\- ]", "_", Path(name).name) or path.name
            if Path(safe).suffix.lower() not in SPREADSHEETS:
                safe += path.suffix
            shutil.copyfile(path, folder / "inputs" / safe)
        log("Reading the statements and listings in your files…")
        data = inputs(folder / "inputs")
        data.request = request
        if not data.statements and not data.tables:
            outcome.error = "No statement or table could be read from the attached spreadsheets."
            return outcome
        context = "INPUTS (what inputs() finds):\n" + data.describe(DESCRIBE_CHARS)
        if data.unread:
            by_file: dict[str, list[str]] = {}
            for item in data.unread:
                source, _, sheet = item.partition(" › ")
                by_file.setdefault(source, []).append(sheet)
            context += "\n\nSheets not read as a statement or table (open them with openpyxl if the request needs them):\n" + "\n".join(
                _raw_view(folder / "inputs" / source, sheets[:3])[:2500] for source, sheets in by_file.items())
        related, checks = _relevant(request, data)
        if related:
            context += "\n\nROWS FROM THE CLIENT'S FILES THAT RELATE TO THE REQUEST ([sheet!row] column: value):\n" + related
        if re.search(r"discrepan|differen|mismatch|\btie|verif|cross|check|everything|all\b", request, re.I):
            if re.search(r"analy[sz]|review|discrepan", request, re.I):  # every line of the statements asked about
                for fs in data.statements[:2]:
                    for line in fs.lines:
                        try:
                            checks += [dict(x, line=line.label) for x in data.crosscheck(line, fs.name)]
                        except (KeyError, StopIteration):
                            pass
            unique = {}
            for x in checks:
                unique.setdefault((x["line"], x["where"], x["period"]), x)
            outcome.crosschecks = list(unique.values())
            outcome.casting = [dict(x, statement=fs.name) for fs in data.statements[:2] for x in data.casting(fs.name)]
        ask = f"{context}\n\nREQUEST: {request}"
        from .procedures import relevant
        planned = relevant(data.procedures(), data, request)
        outcome.procedures = planned
        kinds = sorted({p.kind for p in data.procedures()})
        log(f"Planner agent: {len(data.tables)} listing(s), {len(data.statements)} statement(s)"
            + (f"; kinds of data found: {', '.join(kinds)}" if kinds else "") + ".")
        if planned:
            from .procedures import team_summary
            for line in team_summary(planned):
                log(line + ".")
        from .checks import complete
        if planned and complete(request, planned, [name for _, name in files]):  # nothing is left for the model to write
            outcome.path = _add_procedures(None, planned, data)
            outcome.sheets, outcome.sections = _layout(outcome.path)
            outcome.seconds = time.time() - started_all
            return outcome
        if planned:
            ask += ("\n\nALREADY DONE: the engine performs these procedures itself and puts them on a sheet of their own, "
                    "so do not write them again: " + "; ".join(p.title for p in planned) + ". What they found:\n"
                    + "\n".join(f"- {f}" for p in planned for f in p.findings)[:2500]
                    + "\nWrite only what else the request asks for, on a sheet of its own.")
        asked = _parts_asked(request, data)
        if asked:
            ask += "\n\nTHE REQUEST ASKS FOR (include every one):\n" + "\n".join(f"{n}. {p}" for n, p in enumerate(asked, 1))
        if house_format:
            ask += f"\n\nFORMAT TO FOLLOW (use only the parts relevant to the request):\n{house_format}"
        for helper in ("wp.py", "readers.py", "procedures.py", "asked.py", "audits.py"):
            shutil.copyfile(HERE / helper, folder / helper)
        if not data.statements:
            ask += ("\n\nTHESE FILES HAVE NO BALANCE SHEET OR P&L: they are listings. Work from data.table(...) with the "
                    "listings and columns INPUTS shows; do not call data.statement. A listing gives no previous year and no "
                    "figure per financial statements, so leave out the trend analysis and the comparison with the financial "
                    "statements. Do not copy every record into the working paper: show totals, splits and the largest items.")
        messages = [{"role": "system", "content": SYSTEM.format(guide=wp.guide(bool(data.statements)))},
                    {"role": "user", "content": ask}]
        best, last_error = None, None
        model, why = choose_model()
        if not model:
            if planned:  # the procedures need no model: deliver them
                outcome.path = _add_procedures(None, planned, data)
                outcome.sheets, outcome.sections = _layout(outcome.path)
                outcome.faults = [f"Only the audit procedures were prepared: {why}"]
                return outcome
            outcome.error = why
            return outcome
        outcome.model = model
        if model != CODERS[0]:
            log(f"Using the smaller model {model} so that your Mac stays responsive…")
        for attempt in range(1, ATTEMPTS + 1):
            if cancelled():
                outcome.error = "it was stopped, as you asked"
                return outcome
            if attempt > 1 and time.time() - started_all > MAX_SECONDS:
                break  # deliver the best so far, with what is still wrong, rather than keep the laptop busy
            outcome.attempts = attempt
            log(f"Preparer agent: writing the working paper (attempt {attempt} of {ATTEMPTS})…" if attempt == 1 else
                f"Preparer agent: correcting the working paper (attempt {attempt} of {ATTEMPTS})…")
            try:
                reply = _ask(messages, model=model)
            except OSError as exc:
                if best is None and not planned:
                    outcome.error = f"The local model stopped responding ({exc})."
                last_error = last_error or f"the local model did not answer in {ASK_SECONDS} seconds (the Mac is busy)"
                break
            found = re.search(r"```(?:python)?\s*(.*?)```", reply, re.S)
            code = found.group(1) if found else reply
            for leftover in ("workpaper.xlsx", "report.json"):
                (folder / "output" / leftover).unlink(missing_ok=True)
            log("Checker agent: running it on copies of your files and checking every figure…")
            ok, output = _sandboxed(code, folder)
            result = folder / "output" / "workpaper.xlsx"
            confirmed: list[str] = []
            if ok and result.exists() and planned:
                _add_procedures(result, planned, data)
            if ok:
                problems = _basic_faults(result)
                if not problems:
                    checked = verify(result, data, folder / "output" / "report.json", request=request)
                    problems, confirmed = checked.faults, checked.confirmed
            else:
                problems = [output.strip() or "The program stopped with an error."]
                missing = re.search(r"'(Table|Statement|Inputs|Book|Row|Line)' object has no attribute '(\w+)'", problems[0])
                if missing:  # name what does exist, so the next attempt can use it
                    from . import readers as _r, wp as _w
                    kind = {"Table": _r.Table, "Statement": _r.Statement, "Inputs": _r.Inputs, "Book": _w.Book,
                            "Row": _r.Row, "Line": _r.Line}[missing.group(1)]
                    names = sorted(n for n in dir(kind) if not n.startswith("_"))
                    problems[0] += (f"\n{missing.group(1)} has no {missing.group(2)!r}. What it has: {', '.join(names)}"
                                    + (" (and records: a list of dicts, one per row, keyed by column name)"
                                       if missing.group(1) == "Table" else "") + ".")
            if ok and result.exists() and (best is None or len(problems) < len(best[1])):
                kept = folder / f"best_{attempt}.xlsx"
                shutil.copyfile(result, kept)
                report = folder / "output" / "report.json"
                figures = json.loads(report.read_text()).get("figures", []) if report.exists() else []
                best = (kept, problems, confirmed, figures)
            if DEBUG:
                DEBUG.mkdir(parents=True, exist_ok=True)
                (DEBUG / f"attempt_{attempt}.py").write_text(code, encoding="utf-8")
                (DEBUG / f"attempt_{attempt}.txt").write_text("\n".join(problems) or "passed", encoding="utf-8")
            if not problems:
                break
            if not ok and problems[0] == last_error and attempt >= 3:
                break  # the same error twice: another attempt would only heat the laptop
            last_error = problems[0] if not ok else None
            log(f"Checker agent: found {len(problems)} problem(s); sending them back to the preparer…")
            # Only the latest attempt and what was wrong with it are kept, so the conversation stays small and fast.
            messages = messages[:2] + [{"role": "assistant", "content": reply},
                         {"role": "user", "content": (
                             "The program stopped with this error:\n" + problems[0][-2500:] +
                             "\nOnly the helpers shown in the instructions exist, and only the names shown in INPUTS and "
                             "ROWS: replace every <placeholder> of the EXAMPLE with one of them." if not ok else
                             "The working paper was checked against the input files and has these problems:\n- "
                             + "\n- ".join(problems[:15])[-3500:]) + "\nFix all of them. Reply with the whole corrected program."}]
        if best:
            kept, outcome.faults, outcome.confirmed, outcome.figures = best
            final = Path(tempfile.mkdtemp(prefix="workpaper_")) / "workpaper.xlsx"
            shutil.copyfile(kept, final)
            outcome.path = final
            outcome.sheets, outcome.sections = _layout(final)
            if re.search(r"analy[sz]", request, re.I) and not outcome.faults:
                log("Analyst agent: writing the analysis from the checked figures…")
                try:
                    outcome.analysis = analyse(request, final, data, model=model)
                except OSError:
                    outcome.analysis = []
        elif planned:  # the model's program never ran: the procedures still stand on their own
            error = (last_error or "").strip().splitlines()
            outcome.path = _add_procedures(None, planned, data)
            outcome.sheets, outcome.sections = _layout(outcome.path)
            outcome.faults = ["The local model could not add the rest of what was asked" +
                              (f" ({error[-1][:200]})" if error else "") + "; the audit procedures are complete."]
        elif not outcome.error:
            error = (last_error or "").strip().splitlines()
            outcome.error = "The model could not write a program that runs" + (f" ({error[-1][:300]})." if error else ".")
    _only(None)  # free the memory as soon as the work is done
    outcome.seconds = time.time() - started_all
    return outcome


def _numbers(text: str) -> list[float]:
    found = []
    for m in re.finditer(r"(?<![\w.])-?\(?₹?\s*\d[\d,]*(?:\.\d+)?\)?\s*%?", text):
        raw = m.group().strip()
        value = float(re.sub(r"[^\d.]", "", raw) or 0)
        if raw.startswith("-") or (raw.startswith("(") and not raw.endswith("%")):
            value = -value  # "(12.19%)" beside a figure is a percentage in brackets, not a negative one
        found.append(value / 100 if raw.endswith("%") else value)
    return found


def _supported(value: float, known: list[float]) -> bool:
    if abs(value) < 10 and float(value).is_integer():
        return True  # counts and list positions such as "3 lines" or "top 5"
    for k in known:
        for candidate in (k, abs(k), k * 100, abs(k) * 100, k / 1e6, abs(k) / 1e6, k / 1e7, abs(k) / 1e7, k / 1e5, abs(k) / 1e5):
            if abs(abs(value) - abs(candidate)) <= max(0.0051, abs(candidate) * 0.0006):
                return True
    return False


_FLAG = re.compile(r"\bnon[\s-]*current\b|\bcurrent\b", re.I)


def _flags(text: str) -> set[str]:
    return {"non-current" if re.match(r"non", m.group(), re.I) else "current" for m in _FLAG.finditer(text)}


def _stems(text: str) -> set[str]:
    return {re.sub(r"ie$", "y", part) for w in words(text) for part in w.split("-")} - {"total"}


def _rows(table: list[str], data: Inputs | None) -> list[tuple[str, str, list[float], int]]:
    """(label, grouping, figures) for each row of the working paper; the grouping comes from the statement line."""
    lines = {}
    for statement in (data.statements if data else []):
        for line in statement.lines:
            lines.setdefault(line.label.strip().casefold(), line.section)
    rows = []
    for text in table:
        if text.startswith("PART:") or " | " not in text:
            continue
        label, _, values = text.rpartition(" | ")
        found = re.search(r"\s*\(([^()]*)\)\s*$", label)
        grouping = lines.get(label.strip().casefold())
        if grouping is None and found:
            grouping = found.group(1)
        parts = {k.strip().casefold(): _numbers(v) for k, _, v in (part.rpartition(":") for part in values.split("; "))}
        change = next((v[0] for k, v in parts.items() if "variance" in k and v), None)
        rows.append((label, grouping or "", [v for part in values.split("; ") for v in _numbers(part.rpartition(":")[2])],
                     0 if not change else (1 if change > 0 else -1)))
    return rows


_UP = re.compile(r"increas|\brose\b|\brise|\bgrew|growth|higher|surg|jump|improv|expand|doubl", re.I)
_DOWN = re.compile(r"decreas|\bfell\b|\bfall|declin|lower|drop|reduc|contract|shrank|halv", re.I)


def _described(point: str, rows: list[tuple]) -> bool:
    """Every figure in the point is named with its own line: the line's words are in the same clause, and the clause
    does not call a non-current line current (or the reverse)."""
    claims = re.compile(r"writ(?:e|ten|ing)[\s-]*(?:off|down|back)|impair|repaid|repayment|acqui|disposal|sold", re.I)
    for claim in claims.finditer(point):  # a cause the figures cannot show, unless a line of that name exists
        root = claim.group()[:5].casefold()
        if not any(root in row[0].casefold() for row in rows):
            return False
    heading, colon, body = point.partition(": ")
    if not colon or len(heading) > 140 or _numbers(heading):
        heading, body = "", point  # "Line (grouping): fell by …" names the line once, for every clause after it
    for clause in re.split(r"[,;:]\s+|\.\s+|\s+(?:while|whereas|but|with)\s+", body):
        clause = f"{heading} {clause}" if heading else clause
        said, flags = _stems(clause), _flags(clause)
        up, down = bool(_UP.search(clause)), bool(_DOWN.search(clause))
        claimed = 1 if up and not down else -1 if down and not up else 0
        for value in _numbers(clause):
            if abs(value) < 10 and float(value).is_integer():
                continue
            fits = False
            for label, grouping, figures, direction in (r if len(r) == 4 else (*r, 0) for r in rows):
                if not _supported(value, figures):
                    continue
                needed = _stems(re.sub(r"\s*\([^()]*\)\s*$", "", label) or label)
                hits = len(needed & said)
                if (len(needed) <= 3 and len(needed) - hits > (len(needed) - 1) // 2) or \
                        (len(needed) > 3 and hits < max(2, -(-len(needed) // 3))):
                    continue
                kind = _flags(label) or _flags(grouping.split(" › ")[-1] if grouping else "") or _flags(grouping)
                kind = {"non-current"} if "non-current" in kind else kind
                if flags and kind and not (kind & flags):
                    continue
                if claimed and direction and claimed != direction:
                    continue  # "increased" for a line that fell, or the reverse
                fits = True
                break
            if not fits:
                return False
    return True


def analyse(request: str, path: Path, data: Inputs | None = None, model: str | None = None) -> list[str]:
    """A short written analysis of the checked working paper. A point whose figures are not in it is dropped."""
    table = workpaper_figures(path)
    if not table:
        return []
    known = []
    for line in table:
        known += _numbers(line.rsplit("|", 1)[-1])
    rows = _rows(table, data)
    shown = []
    for text in table:  # each row with its grouping, so the writer cannot mistake a non-current line for a current one
        label = text.rpartition(" | ")[0]
        grouping = next((r[1] for r in rows if r[0] == label and r[1]), "")
        shown.append(text if text.startswith("PART:") or not grouping or grouping in label else
                     text.replace(label, f"{label} [{grouping}]", 1))
    movements = []
    for label, grouping, numbers, direction in rows:
        if len(numbers) == 4 and direction:
            py, cy, change, pct = numbers
            where = f" [{grouping.split(' › ')[-1]}]" if grouping and grouping not in label else ""
            movements.append((abs(change), f"{label}{where}: {'rose' if change > 0 else 'fell'} by {abs(change):,.2f}"
                              + (f" ({abs(pct):.2%})" if py else "") + f", from {py:,.2f} to {cy:,.2f}"))
    movements = [text for _, text in sorted(movements, reverse=True)[:14]]
    facts = ("\n\nTHE LARGEST MOVEMENTS, worked out from the figures above (their direction words are correct; keep "
             "them, and the figures, exactly):\n" + "\n".join(f"- {m}" for m in movements)) if movements else ""
    prompt = ("Below are the checked figures of an audit working paper: each PART, then one row per line as "
              "'line [grouping] | column: value; …'.\n" + "\n".join(shown) + facts + f"\n\nREQUEST: {request}\n\n"
              "Write the analysis the request asks for, as an experienced auditor would: 4 to 8 short bullet points about "
              "the largest movements listed above, relating each to the lines it explains (which lines make up a total "
              "or a profit figure). Expenses and losses that rose reduce profit. Quote the figures in every point. "
              "State only what the figures show; do not guess reasons they cannot show (share issues, recoveries, plans). Use only figures from the table, quoted as they appear "
              "there with their units, and name each figure's line exactly as the table does (say non-current or current "
              "as its grouping shows; a figure of one line must not be described as another line's). Be careful with direction: say which figure is higher. "
              "No recommendations, review points or procedures. Reply with the bullet points only.")
    # The model that wrote the working paper is already in memory: loading a second one is what froze the Mac.
    reply = _ask([{"role": "user", "content": prompt}], model=model or MODEL)
    points = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*", "", line).replace("**", "").strip() for line in reply.splitlines()]
    advice = re.compile(r"investigat|should|recommend|needs? to|further (?:review|work)|suggest|ensure|follow[- ]up", re.I)
    # Reasons the figures cannot show ("either issued new shares or …", "could indicate …") are guesses, not analysis.
    guess = re.compile(r"\beither\b.+\bor\b|could (?:indicate|be|mean|reflect)|may (?:indicate|be|reflect|have)|might|"
                       r"possibly|perhaps|likely|probably|potential(?:ly)?\b", re.I)
    kept = []
    for point in points:
        # Keep what the figures show; leave out the sentences that guess at reasons or give advice.
        sentences = [x for x in re.split(r"(?<=[.!?])\s+(?=[A-Z])", point)
                     if x and not advice.search(x) and not guess.search(x)]
        point = " ".join(sentences).strip()
        if point and _numbers(point) and all(_supported(v, known) for v in _numbers(point)) and _described(point, rows):
            kept.append(point)
    return kept[:8]
