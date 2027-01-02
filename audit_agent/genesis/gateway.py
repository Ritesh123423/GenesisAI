"""The one door to every language model. No other module of the program opens a connection to one
(tests/test_one_gateway.py fails when one does).

* Local inference (Ollama) is the baseline and needs no permission. One model of 7B to 9B does all the work: it is
  a setting, it is never loaded beside another one, its window is at most 8,192 tokens, it leaves memory five
  minutes after the last call and at once when a job is done. A larger model is refused, whoever asks for it.
* External providers (Gemini, Grok, any OpenAI-compatible endpoint) are off by default. One is used only when
  all of these hold: it is enabled in the policy file, its API key is in the environment, the zero-spend guard
  allows it, and — when the request carries client evidence — the engagement has been approved for it. Even then it
  never receives a file: only column headings and up to five sample rows with the names masked (``Outline``), and in
  every word that goes out the names of all files of the engagement are replaced (``mask_names``).
* No model checks its own plan while another one may be asked (``Call.avoid_model``).
* Each call is timed, retried on transient faults, validated when structured output is asked for, and recorded
  in a usage log (no prompt text is logged, only sizes, model, latency and outcome).
* When no reasoning engine is reachable the gateway says so plainly; callers fall back to deterministic work
  and must not claim AI execution.
"""

from __future__ import annotations

import contextlib
import functools
import json
import os
import re
import socket
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

# Roles a task can ask for.
ROLES = ("chat", "reason", "code", "extract")

DEFAULT_MODEL = "qwen2.5-coder:7b"            # the one model, unless the settings name another
DEFAULT_BASE_URL = "http://localhost:11434"
LARGEST_MODEL_B = 9.9                          # billions of parameters: a larger one does not run on a 16 GB Mac
SMALLEST_CHECKER_B = 7.0                       # a smaller one is no judge of what this one plans, and loading it in between costs more than it tells
MAX_CONTEXT = 8192
KEEP_ALIVE_SECONDS = 300
KEEP_ALIVE = "5m"
SHARE_OF_RAM = float(os.environ.get("GENESIS_MODEL_SHARE_OF_RAM", "0.6"))   # the most of the Mac's memory a model may hold
RESERVE_GB = float(os.environ.get("GENESIS_MEMORY_RESERVE_GB", "3.0"))      # left free for macOS and the user's own apps

# socket.timeout only became an alias of TimeoutError in Python 3.10.
TIMEOUTS = (TimeoutError, socket.timeout)
HTTPError, URLError = urllib.error.HTTPError, urllib.error.URLError


class GatewayError(RuntimeError):
    """A model call could not be made or did not return a usable answer. ``failed`` holds what went wrong at each try, the last one last."""

    failed: tuple[Exception, ...] = ()


class NotPermitted(GatewayError):
    """The policy forbids this call (zero-spend guard, privacy, provider disabled, or a model too large for the Mac)."""


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat(timespec="seconds")


# ------------------------------------------------------------------------------------------ the local model
@dataclass
class _Local:
    """The settings of the one local model, and what the program knows about its use."""

    model: str = DEFAULT_MODEL
    base_url: str = ""
    used: str = ""                     # the address the model was called at since it was last unloaded
    jobs: int = 0
    policy: Path | None = None         # where the user's choice of an external provider is kept
    names: Callable[[str], Iterable[str]] | None = None      # the names in the files of an engagement (names.py), asked for when something is about to go out
    looked: tuple[str, str, float] = ("", "", 0.0)
    freed: float = -1000.0             # when a model last left memory


_local = _Local()
_one = threading.RLock()               # one call at a time: a 16 GB Mac cannot hold two models
_count = threading.Lock()


def configure(model: str | None = None, base_url: str | None = None, policy: Path | None = None, names: Callable[[str], Iterable[str]] | None = None) -> None:
    """What the settings say. Everything that uses a model reads it from here."""
    _local.model = model or DEFAULT_MODEL
    _local.base_url = (base_url or "").rstrip("/")
    _local.policy = policy
    _local.names = names


def local_model() -> str:
    return os.environ.get("GENESIS_MODEL") or _local.model


def base_url(given: str | None = None) -> str:
    return (given or _local.base_url or os.environ.get("GENESIS_OLLAMA_URL") or os.environ.get("OLLAMA_HOST")
            or DEFAULT_BASE_URL).rstrip("/")


def billions(name: str, parameters: str = "") -> float:
    """A model's size in billions of parameters, from what Ollama says or else from its name (0 when neither tells)."""
    for text in (parameters, name.rsplit("/", 1)[-1]):
        match = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*b(?![a-z])", str(text or ""), re.I)
        if match:
            return float(match.group(1))
    return 0.0


def too_large(name: str, parameters: str = "") -> bool:
    return billions(name, parameters) > LARGEST_MODEL_B


def refusal(name: str) -> str:
    return (f"{name} is larger than this program may use: only a model of up to 9B runs on a 16 GB Mac without slowing it "
            f"down. Choose one in the model settings (the usual one is {DEFAULT_MODEL}).")


def seconds_of(keep_alive: Any) -> float:
    """"5m" -> 300. A negative time means for ever."""
    match = re.fullmatch(r"(-?\d+(?:\.\d+)?)\s*(ms|s|m|h)?", str(keep_alive).strip())
    if not match:
        return KEEP_ALIVE_SECONDS
    return float(match.group(1)) * {"ms": 0.001, "s": 1, "m": 60, "h": 3600, None: 1}[match.group(2)]


def _send(url: str, body: dict[str, Any] | None = None, headers: dict[str, str] | None = None, timeout: float = 5) -> Any:
    """The only place in the program where a request to a model leaves it."""
    request = urllib.request.Request(url, json.dumps(body).encode() if body is not None else None,
                                     {"Content-Type": "application/json", **(headers or {})}, method="GET" if body is None else "POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read().decode("utf-8")


def ask_ollama(path: str, base: str | None = None) -> dict[str, Any]:
    """What Ollama says about itself (/api/tags, /api/ps). Raises OSError or ValueError when it says nothing usable."""
    found = json.loads(_send(f"{base_url(base)}{path}"))
    if not isinstance(found, dict):
        raise ValueError("Ollama did not answer with an object")
    return found


def installed(base: str | None = None) -> list[dict[str, Any]]:
    """The installed models as Ollama lists them, or an empty list when it cannot be reached."""
    try:
        listed = ask_ollama("/api/tags", base).get("models", [])
    except Exception:  # whatever is wrong is reported by the call itself
        return []
    return [m for m in listed if isinstance(m, dict)] if isinstance(listed, list) else []


def loaded(base: str | None = None) -> list[str]:
    try:
        return [str(m.get("name") or m.get("model")) for m in ask_ollama("/api/ps", base).get("models", [])]
    except Exception:  # unknown is treated as nothing loaded: the call itself reports what is wrong
        return []


def unload(model: str, base: str | None = None) -> None:
    """Free a model's memory now."""
    with contextlib.suppress(OSError, ValueError):
        _send(f"{base_url(base)}/api/generate", {"model": model, "keep_alive": 0}, timeout=30)
        _local.freed = time.monotonic()


def only(model: str | None, base: str | None = None) -> None:
    """Keep at most this model in memory: on a 16 GB Mac two of them push everything else into swap, which is what
    makes the laptop freeze and heat up. ``None`` empties the memory."""
    for name in loaded(base):
        if name != model:
            unload(name, base)
    if model is None:
        _local.used, _local.looked = "", ("", "", 0.0)


@contextlib.contextmanager
def job() -> Iterator[None]:
    """A piece of work that may call the model. When the last one that is running ends, the model leaves memory."""
    with _count:
        _local.jobs += 1
    try:
        yield
    finally:
        with _count:
            _local.jobs -= 1
            last = _local.jobs == 0
        if last and _local.used:
            only(None, _local.used)


def total_gb() -> float:
    try:
        return int(subprocess.run(["/usr/sbin/sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                  timeout=5).stdout.strip()) / 1e9
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def free_gb() -> float:
    """Memory macOS can give a new program without swapping: its own "memory free percentage" of the total."""
    try:
        level = int(subprocess.run(["/usr/sbin/sysctl", "-n", "kern.memorystatus_level"], capture_output=True,
                                   text=True, timeout=5).stdout.strip())
        return total_gb() * level / 100
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0.0


def need_gb(size: float) -> float:
    """The model's weights plus what running it takes (its window, the GPU's buffers, the program's copies of the
    workbook). Measured on a 16 GB M4 with a 12,288-token window: a 9.0 GB model held 11 GB once loaded."""
    return size * (1.0 + 0.22 * MAX_CONTEXT / 12288) + 0.3


def room_for(size: float, just_freed: bool = False, measure: Callable[[], float] | None = None) -> float:
    """The memory that is free for a model of this size. macOS takes a few seconds to hand back what the last model held,
    so when one has just gone the answer is given once it fits, or after eight seconds."""
    measure = measure or free_gb
    free = measure()
    for _ in range(16 if just_freed else 0):
        if not free or free - need_gb(size) >= RESERVE_GB:
            break
        time.sleep(0.5)
        free = max(free, measure())
    return free


def no_room(free: float, size: float) -> str:
    return (f"Your Mac has about {free:.1f} GB of memory free, and the local model needs about {need_gb(size) + RESERVE_GB:.1f} GB "
            "to run without slowing the Mac down. Close some apps or browser tabs and send the request again.")


def _ready(body: dict[str, Any], base: str) -> dict[str, Any]:
    """The request as it may be sent: a model the Mac can hold, alone in memory, with the limits on its window and stay."""
    model = str(body.get("model") or local_model())
    if too_large(model):
        raise NotPermitted(refusal(model))
    seen, where, when = _local.looked
    if (seen, where) != (model, base) or time.monotonic() - when > 60:
        there = loaded(base)
        for other in there:
            if other != model:
                unload(other, base)
        if model not in there:  # it is about to be loaded: is there room?
            details = next((m for m in installed(base) if m.get("name") == model), {})
            if too_large(model, str((details.get("details") or {}).get("parameter_size") or "")):
                raise NotPermitted(refusal(model))
            size = float(details.get("size") or 0) / 1e9
            free = room_for(size, bool(there) or time.monotonic() - _local.freed < 20) if size > 0.5 else 0.0
            if free and free - need_gb(size) < RESERVE_GB:
                raise NotPermitted(no_room(free, size))
        _local.looked = (model, base, time.monotonic())
    options = dict(body.get("options") or {})
    options["num_ctx"] = min(int(options.get("num_ctx") or MAX_CONTEXT), MAX_CONTEXT)
    stay = body.get("keep_alive", KEEP_ALIVE)
    if not 0 <= seconds_of(stay) <= KEEP_ALIVE_SECONDS:
        stay = KEEP_ALIVE
    _local.used = base
    return {**body, "model": model, "stream": False, "keep_alive": stay, "options": options}


def chat_local(body: dict[str, Any], *, base: str | None = None, timeout: float = 120, role: str = "") -> Any:
    """Send one chat request to the local model and return Ollama's answer as text. For the calls no other model may answer: those with tools,
    and those of the programs the model writes. Raises what the connection raises (OSError and its kinds), or NotPermitted."""
    where, start, outcome, usage = base_url(base), time.monotonic(), "ok", {}
    try:
        with _one:
            answer = _send(f"{where}/api/chat", _ready(body, where), timeout=timeout)
        try:
            data = json.loads(answer)
            usage = {"prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}
        except (TypeError, ValueError, AttributeError):
            outcome = "unreadable"
        return answer
    except Exception as exc:
        outcome = "not_permitted" if isinstance(exc, NotPermitted) else type(exc).__name__
        raise
    finally:
        note(None, {"provider": "ollama", "model": str(body.get("model") or local_model()), "role": role or ("tools" if body.get("tools") else "code"), "local": True, "engagement": "",
                    "seconds": round(time.monotonic() - start, 2), "outcome": outcome, "prompt_chars": sum(len(m.get("content") or "") for m in body.get("messages") or []), **usage})


def note(home: Path | None, entry: dict[str, Any]) -> None:
    """One line for one model call in model_usage.jsonl: how long, how much and how it ended, never what was said."""
    place = home or (_local.policy.parent if _local.policy else None)
    if place is None:
        return
    try:
        place.mkdir(parents=True, exist_ok=True)
        with (place / "model_usage.jsonl").open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": _now(), **entry}) + "\n")
    except OSError:
        pass                                             # an answer is not lost because its line could not be written


# --------------------------------------------------------------------------------------------------- policy
@dataclass
class Policy:
    """What the user allows. Stored as JSON beside the workspace data; defaults are the safe ones."""

    external_enabled: dict[str, bool] = field(default_factory=dict)   # provider -> enabled by the user
    free_tier_confirmed: dict[str, bool] = field(default_factory=dict)  # provider -> user confirmed it costs nothing
    approved_engagements: dict[str, list[str]] = field(default_factory=dict)  # provider -> engagement ids
    spend_limit: float = 0.0  # hard zero-spend guard; anything above 0 needs an explicit change by the user

    @classmethod
    def load(cls, path: Path | None) -> "Policy":
        if path and path.exists():
            try:
                raw = json.loads(path.read_text())
                return cls(**{k: raw[k] for k in cls.__dataclass_fields__ if k in raw})
            except (ValueError, TypeError):
                pass
        return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.__dict__, indent=2))


# ------------------------------------------------------------------------------- what may leave the computer
SAMPLE_ROWS = 5
_MOST_TABLES, _MOST_COLUMNS, _MOST_REQUEST = 12, 60, 1500
_IDS = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"                       # e-mail
                  r"|\b\d{2}[A-Z]{5}\d{4}[A-Z][A-Z\d]Z[A-Z\d]\b"          # GSTIN
                  r"|\b[A-Z]{5}\d{4}[A-Z]\b"                             # PAN
                  r"|\b[A-Z]{4}0[A-Z\d]{6}\b"                            # IFSC
                  r"|(?<![\d,.])\+?\d(?:[ -]?\d){8,}(?![\d,.])", re.I)    # account, phone, Aadhaar and card numbers
_COMPANY = re.compile(r"\b[A-Z][\w&.'-]*\s+(?:(?:[A-Z][\w&.'-]*|&)\s+){0,5}?(?:(?:Pvt|Private)\.?\s+)?(?:Ltd|(?P<word>Limited|Corporation|Bank)|LLP|Inc|Corp|& Co)\b\.?", re.I)
_FIGURE = re.compile(r"\(?-?\s*(?:₹|rs\.?|inr)?\s*-?\d[\d,]*(?:\.\d+)?\s*%?\)?\s*(?:dr|cr)?\.?", re.I)
_DAY = re.compile(r"\d{1,4}[-/. ](?:\d{1,2}|[a-z]{3,9})[-/. ]\d{2,4}(?:[ T]\d{2}:\d{2}(?::\d{2})?)?", re.I)


@functools.lru_cache(maxsize=1)
def _ordinary() -> frozenset[str]:
    """Words that name nobody by themselves: the everyday ones, and those by which the program tells one kind of document from another."""
    from audit_agent.genesis.planner import _LITTLE
    from audit_agent.tools.document_classifier import DOCUMENT_TYPES
    from audit_agent.workpapers.corrections import _everyday
    return _everyday() | _LITTLE | {w for kind in DOCUMENT_TYPES.values() for part in ("anchors", "strong", "weak") for said in kind[part] for w in said.split()}


def _companies(text: str) -> list[tuple[int, int]]:
    """Where companies stand in a text, in capitals or not. In small letters nothing shows where a name begins: everyday words in front do not
    belong to it, and "the opening bank balance" names nobody."""
    from audit_agent.genesis.planner import _LITTLE
    out = []
    for m in _COMPANY.finditer(text):
        words = [(w.start() + m.start(), w.group()) for w in re.finditer(r"\S+", m.group())]
        ends = next(n for n, (_, w) in enumerate(words) if re.fullmatch(r"(?:pvt|private|ltd|limited|corporation|bank|llp|inc|corp)\.?", w, re.I) or w == "&" and n == len(words) - 2)
        first = ends
        while first and (words[first - 1][1].casefold() not in _LITTLE or first > 1 and words[first - 2][1][0].isupper() and words[first][1][0].isupper()):
            first -= 1                                     # "Steel Authority of India Ltd" is one name, "balance of sharma traders ltd" is none before "sharma"
        named = [n for n in range(first, ends) if words[n][1][0].isupper() or words[n][1] != "&" and words[n][1].casefold() not in _ordinary()]
        if not named and (m["word"] and len(words) == ends + 1 or first == ends):
            continue
        out.append((words[named[0] if named else first][0], m.end()))
    return out


def companies_in(text: str) -> list[str]:
    return [text[a:b] for a, b in _companies(text)]


def mask_names(text: str, names: Iterable[str] | Mapping[str, str], spared: Collection[str] | None = ()) -> str:
    """A text in which each of these names, in any case and spacing, is replaced by "name N": the number of its place, or what ``names`` calls it.
    Whole words only. A word that is only a part of a name ("Mehta" of "Mehta Textiles") goes as well, unless it is an everyday word or one of
    ``spared``; None spares every part."""
    from audit_agent.genesis import wording
    called = names if isinstance(names, Mapping) else {n: f"name {k}" for k, n in enumerate(dict.fromkeys(names), 1)}
    whole: dict[tuple[str, ...], str] = {}
    for name, label in called.items():
        for written in (name, name.replace("&", " and ")):
            if words := tuple(wording.split(written)):
                whole.setdefault(words, label)
    if not whole:
        return text
    text = unicodedata.normalize("NFC", text)
    there = [(m.start(), m.end(), m.group().casefold()) for m in wording._WORD.finditer(text)]
    here = {w for _, _, w in there}
    part: dict[str, str] = {}
    for words, label in whole.items() if spared is not None else ():
        for w in here.intersection(words):
            if len(w) > 2 and not w.isdigit():
                part[w] = label if part.get(w, label) == label else "(name)"      # a word of several names
    part = {w: label for w, label in part.items() if w not in _ordinary() and w not in (spared or ())}
    out: list[str] = []
    longest, at, n = max(map(len, whole)), 0, 0
    while n < len(there):
        size = next((k for k in range(min(longest, len(there) - n), 0, -1) if tuple(w for _, _, w in there[n:n + k]) in whole), 0)
        label = whole[tuple(w for _, _, w in there[n:n + size])] if size else part.get(there[n][2], "")
        if label:
            out += [text[at:there[n][0]], label]
            at = there[n + max(size, 1) - 1][1]
        n += max(size, 1)
    return "".join([*out, text[at:]])


@dataclass
class Outline:
    """All an external provider may ever see of a client's files: the column headings, and up to five rows of each table
    in which every name is replaced by "name 1", "name 2"… and every number that identifies someone by "id 1"…
    File and sheet names stay here too."""

    tables: list[dict[str, Any]] = field(default_factory=list)   # {"headings": [...], "rows": [[...], ...]}

    def __post_init__(self) -> None:
        self.tables = [{"headings": [str(h) for h in t.get("headings", [])[:_MOST_COLUMNS]],
                        "rows": [list(r)[:_MOST_COLUMNS] for r in t.get("rows", [])[:SAMPLE_ROWS]]} for t in self.tables[:_MOST_TABLES]]
        self._names: dict[str, str] = {}
        self._known: dict[str, str] = {}                   # every name of the engagement's files, also those in no row that is shown

    def _mask(self, value: Any) -> str:
        if value is None or value != value:
            return ""
        if isinstance(value, bool) or isinstance(value, (date, datetime)):
            return str(value)
        text = re.sub(r"\s+", " ", str(value)).strip()
        if not text or _DAY.fullmatch(text):
            return text
        if _IDS.fullmatch(text):
            return self._called(text, "id")
        if isinstance(value, (int, float)) or _FIGURE.fullmatch(text):
            return text if len(re.sub(r"\D", "", text.split(".")[0])) < 9 or "," in text or "." in text else self._called(text, "id")
        return self._called(text, "name")

    def _called(self, text: str, kind: str) -> str:
        key = text.casefold()
        if key not in self._names:
            self._names[key] = f"{kind} {sum(v.startswith(kind) for v in self._names.values()) + 1}"
        return self._names[key]

    def called(self, names: Iterable[str]) -> dict[str, str]:
        """What each name is called outside: as in the rows that are shown, or with a number of its own."""
        self.shown()
        kept = [" ".join(n.split()).casefold() for n in names]
        new = [n for n in dict.fromkeys(kept) if n and n not in self._names]
        first = sum(v.startswith("name") for v in self._names.values()) + 1
        numbered = {**self._names, **{n: f"name {k}" for k, n in enumerate(new, first)}}
        self._known = {n: numbered[n] for n in kept if n}
        return numbered

    def headings(self, n: int) -> list[str]:
        """The headings of a table as they go out: one can be a name itself, where a table has a column for each party."""
        return [mask_names(_IDS.sub("(id)", h), self._known, None) for h in self.tables[n]["headings"]]

    def shown(self) -> str:
        lines = []
        for n, table in enumerate(self.tables, 1):
            lines.append(f"Table {n}. Columns: " + " | ".join(self.headings(n - 1)))
            lines += [f"  row {k}: " + " | ".join(self._mask(v) for v in row) for k, row in enumerate(table["rows"], 1)]
        return "\n".join(lines)

    def cover(self, text: str) -> str:
        """The user's words, without a name or number that identifies someone."""
        self.shown()  # so that every name in the rows is known
        for name in sorted(self._names, key=len, reverse=True):
            if len(name) > 2:
                text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", self._names[name], text, flags=re.I)
        text = _IDS.sub("(id)", text)
        for a, b in reversed(_companies(text)):
            text = f"{text[:a]}(name){text[b:]}"
        return text[:_MOST_REQUEST]


def holds_rows(text: str) -> bool:
    """Whether a text holds rows of a file: a line with two figures, or with the separators of a table."""
    return any(len(re.findall(r"\d[\d,.]*", line)) >= 2 or line.count("|") > 1 or "\t" in line for line in text.splitlines())


def outgoing(call: "Call") -> list[dict[str, str]]:
    """The messages of a call as an external provider gets them, or NotPermitted when they cannot be made safe.
    With an outline they are built anew from the program's own instruction, the user's covered words and the outline.
    Without one only a short question goes, never text that holds rows of a file. In both every name of the engagement's files is replaced."""
    names = tuple(_local.names(call.engagement_id)) if _local.names is not None and call.engagement_id else ()      # NotPermitted when a file cannot be read
    if call.outline is not None:
        called = call.outline.called(names)
        headings = {w.casefold() for n in range(len(call.outline.tables)) for h in call.outline.headings(n) for w in re.findall(r"\w+", h)}
        return [{"role": "system", "content": call.instruction},
                {"role": "user", "content": f"REQUEST: {call.outline.cover(mask_names(call.request, called, headings))}\n\nTABLES\n{call.outline.shown()}"}]
    own = [bool(call.instruction) and m.get("role") == "system" and m.get("content") == call.instruction for m in call.messages]     # the program's own words
    said = [m.get("content") or "" for m, ours in zip(call.messages, own) if not ours]
    if sum(map(len, said)) > _MOST_REQUEST or any(map(holds_rows, said)):
        raise NotPermitted("This request holds the contents of a file, and those never leave this computer.")
    return [{"role": m["role"], "content": call.instruction if ours else Outline().cover(mask_names(m.get("content") or "", names))} for m, ours in zip(call.messages, own)]


# ------------------------------------------------------------------------------------------------ providers
class Provider:
    name = "provider"
    local = False

    def models(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def reachable(self) -> tuple[bool, str]:
        raise NotImplementedError

    def chat(self, model: str, messages: list[dict[str, str]], *, timeout: float, json_mode: bool,
             options: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """(reply text, usage) or raise GatewayError."""
        raise NotImplementedError


def _post(url: str, body: dict, headers: dict[str, str], timeout: float) -> dict:
    try:
        return json.loads(_send(url, body, headers, timeout))
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise GatewayError("rate_limited") from exc
        raise GatewayError(f"http_{exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise GatewayError(f"{type(exc).__name__}: {exc}") from exc


class OllamaProvider(Provider):
    name, local = "ollama", True

    def __init__(self, base: str | None = None, only: str = ""):
        self._base, self._only = base, only              # ``only``: the one model a client was set to; the call itself tells whether it is there

    @property
    def base_url(self) -> str:
        return base_url(self._base)

    def reachable(self) -> tuple[bool, str]:
        if self._only:
            return True, ""
        try:
            ask_ollama("/api/tags", self._base)
            return True, ""
        except (OSError, ValueError) as exc:
            return False, f"Ollama is not reachable at {self.base_url} ({type(exc).__name__})."

    def models(self) -> list[dict[str, Any]]:
        if self._only:
            return [{"provider": self.name, "model": self._only, "size_gb": 0.0, "parameters": "", "family": "", "local": True}]
        out = []
        for m in installed(self._base):
            details = m.get("details") or {}
            out.append({"provider": self.name, "model": m.get("name", ""), "size_gb": round(m.get("size", 0) / 1e9, 2),
                        "parameters": details.get("parameter_size", ""), "family": details.get("family", ""),
                        "local": True})
        return out

    def chat(self, model, messages, *, timeout, json_mode, options):
        body: dict[str, Any] = {"model": model, "messages": messages, "truncate": False,
                                "keep_alive": options.get("keep_alive", KEEP_ALIVE),
                                "options": {"num_ctx": options.get("num_ctx", MAX_CONTEXT), "temperature": options.get("temperature", 0.1)}}
        if options.get("num_predict"):
            body["options"]["num_predict"] = options["num_predict"]
        if json_mode or options.get("schema"):
            body["format"] = options.get("schema") or "json"
        if model.startswith("qwen3"):
            body["think"] = False
        if options.get("chances"):                       # how sure the model is of each word
            body |= {"logprobs": True, "top_logprobs": 8}
        where = self.base_url
        with _one:
            data = _post(f"{where}/api/chat", _ready(body, where), {}, timeout)
        text = (data.get("message") or {}).get("content")
        if not isinstance(text, str):
            raise GatewayError("empty_reply")
        return text, {"prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count"), **({"ended": data["done_reason"]} if data.get("done_reason") else {}),
                      **({"chances": data["logprobs"]} if options.get("chances") and data.get("logprobs") else {})}


class OpenAICompatibleProvider(Provider):
    """Any endpoint that speaks the OpenAI chat-completions format (xAI Grok, and others the user adds)."""

    local = False

    def __init__(self, name: str, base_url: str, key_env: str, default_models: list[str]):
        self.name, self.base_url, self.key_env, self.default_models = name, base_url.rstrip("/"), key_env, default_models

    def _key(self) -> str:
        return os.environ.get(self.key_env, "")

    def reachable(self) -> tuple[bool, str]:
        return (True, "") if self._key() else (False, f"No API key in {self.key_env}.")

    def models(self) -> list[dict[str, Any]]:
        if not self._key():
            return []
        return [{"provider": self.name, "model": m, "size_gb": 0, "parameters": "", "family": "", "local": False}
                for m in self.default_models]

    def chat(self, model, messages, *, timeout, json_mode, options):
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": options.get("temperature", 0.1)}
        if json_mode:
            schema = options.get("schema")
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}} \
                if schema else {"type": "json_object"}
        data = _post(f"{self.base_url}/chat/completions", body, {"Authorization": f"Bearer {self._key()}"}, timeout)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("empty_reply") from exc
        usage = data.get("usage") or {}
        return text, {"prompt_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}


class GeminiProvider(Provider):
    name, local = "gemini", False
    key_env = "GEMINI_API_KEY"

    def __init__(self, default_models: list[str] | None = None):
        self.default_models = default_models or ["gemini-2.5-flash"]

    def reachable(self) -> tuple[bool, str]:
        return (True, "") if os.environ.get(self.key_env) else (False, f"No API key in {self.key_env}.")

    def models(self) -> list[dict[str, Any]]:
        if not os.environ.get(self.key_env):
            return []
        return [{"provider": self.name, "model": m, "size_gb": 0, "parameters": "", "family": "gemini", "local": False}
                for m in self.default_models]

    def chat(self, model, messages, *, timeout, json_mode, options):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {"contents": contents, "generationConfig": {"temperature": options.get("temperature", 0.1)}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        data = _post(url, body, {"x-goog-api-key": os.environ.get(self.key_env, "")}, timeout)
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("empty_reply") from exc
        usage = data.get("usageMetadata") or {}
        return text, {"prompt_tokens": usage.get("promptTokenCount"), "output_tokens": usage.get("candidatesTokenCount")}


SENT_OUTSIDE = (f"Only the column headings and up to {SAMPLE_ROWS} sample rows of each table are sent, with every name and identifying number "
                "replaced, together with your request in the same way. A file never leaves this computer.")


def external_settings(path: Path | None = None) -> dict[str, Any]:
    """The one slot for an external provider, as the settings page shows it. Keys stay in the environment."""
    policy = Policy.load(path or _local.policy)
    offered = [p for p in default_providers() if not p.local]
    active = next((p.name for p in offered if policy.external_enabled.get(p.name)), "")
    return {"provider": active, "free_of_charge": bool(active and policy.free_tier_confirmed.get(active)),
            "engagements": policy.approved_engagements.get(active, []) if active else [], "sends": SENT_OUTSIDE,
            "providers": [{"name": p.name, "key_env": getattr(p, "key_env", ""), "key_present": p.reachable()[0]} for p in offered]}


def save_external(path: Path, provider: str, free_of_charge: bool, engagements: list[str]) -> dict[str, Any]:
    """Switch one external provider on, or all of them off (an empty name)."""
    if provider and provider not in {p.name for p in default_providers() if not p.local}:
        raise ValueError(f"Unknown external provider: {provider}")
    policy = Policy() if not provider else Policy(external_enabled={provider: True}, free_tier_confirmed={provider: free_of_charge},
                                                  approved_engagements={provider: [str(e) for e in engagements]})
    policy.save(path)
    return external_settings(path)


def default_providers() -> list[Provider]:
    return [OllamaProvider(),
            GeminiProvider(),
            OpenAICompatibleProvider("grok", "https://api.x.ai/v1", "XAI_API_KEY", ["grok-3-mini"])]


# ------------------------------------------------------------------------------------------------- routing
def _role_fit(model: dict[str, Any], role: str) -> float:
    """How well a model's kind suits a role, from its name and family. Benchmarks override this when present."""
    name = model["model"].casefold()
    coder = any(w in name for w in ("coder", "code", "starcoder", "deepseek-coder"))
    embed = "embed" in name
    if embed:
        return 0.0
    if role == "code":
        return 1.0 if coder else 0.5
    if role in ("reason", "extract"):
        return 0.6 if coder else 1.0
    return 0.5 if coder else 1.0  # chat


def _size_score(model: dict[str, Any]) -> float:
    match = re.search(r"(\d+(?:\.\d+)?)\s*b", str(model.get("parameters") or model["model"]), re.I)
    return float(match.group(1)) if match else model.get("size_gb", 0) * 2


def _fits_memory(model: dict[str, Any]) -> bool:
    """A local model is used only if it can run without pushing the Mac into swap."""
    if too_large(model["model"], str(model.get("parameters") or "")):
        return False
    total = total_gb()
    return not total or need_gb(model.get("size_gb", 0)) <= SHARE_OF_RAM * total


@dataclass
class Call:
    role: str
    messages: list[dict[str, str]]
    confidential: bool = True          # carries client evidence unless the caller says otherwise
    engagement_id: str = ""
    json_keys: tuple[str, ...] = ()    # when set, the reply must be a JSON object with these keys
    timeout: float = 120.0
    retries: int = 1
    options: dict[str, Any] = field(default_factory=dict)
    prefer_local: bool = True
    schema: dict[str, Any] | None = None  # when set, the reply is held to this JSON schema (as far as the provider can)
    model: str = ""                    # one model for a whole assignment, so a small Mac never swaps between two
    avoid_model: str = ""              # the model whose work is checked: it is asked only when no other one may be, or none answers
    outline: Outline | None = None     # what an external provider gets in place of the messages, with the two below
    instruction: str = ""              # the program's own words, which hold nothing of the client
    request: str = ""                  # the user's words


@dataclass
class Reply:
    text: str
    data: dict[str, Any] | None
    provider: str
    model: str
    seconds: float
    usage: dict[str, Any]
    chances: list[dict[str, Any]] = field(default_factory=list)      # the words of the answer with the chances of the others, when the call asks for them


class Gateway:
    def __init__(self, home: Path | None = None, providers: list[Provider] | None = None):
        self.home = Path(home) if home else None
        self.providers = providers if providers is not None else default_providers()
        own = self.home / "model_policy.json" if self.home else None
        self.policy = Policy.load(own if own and own.exists() else _local.policy)
        self.benchmarks: dict[str, dict[str, float]] = {}
        if self.home and (self.home / "model_benchmarks.json").exists():
            try:
                self.benchmarks = json.loads((self.home / "model_benchmarks.json").read_text())
            except ValueError:
                self.benchmarks = {}

    # ------------------------------------------------------------------ permissions
    def permitted(self, provider: Provider, call: Call | None = None) -> tuple[bool, str]:
        if provider.local:
            return True, ""
        if not self.policy.external_enabled.get(provider.name):
            return False, f"{provider.name} is not enabled. External providers are off unless you turn one on."
        if self.policy.spend_limit <= 0 and not self.policy.free_tier_confirmed.get(provider.name):
            return False, (f"Zero-spend guard: {provider.name} has not been confirmed as free of charge, "
                           "so it is not used.")
        if call is not None and call.confidential and \
                call.engagement_id not in self.policy.approved_engagements.get(provider.name, []):
            return False, (f"This request carries client evidence, and engagement {call.engagement_id or '(none)'} "
                           f"has not been approved for {provider.name}. It stays local.")
        return True, ""

    # ------------------------------------------------------------------ discovery
    def status(self) -> dict[str, Any]:
        out = {"checked_at": _now(), "providers": [], "reasoning_available": False}
        for provider in self.providers:
            ok, why = provider.reachable()
            allowed, reason = self.permitted(provider)
            models = provider.models() if ok else []
            out["providers"].append({"provider": provider.name, "local": provider.local, "reachable": ok,
                                     "permitted": allowed, "reason": why or reason, "models": models})
            if ok and allowed and any(_role_fit(m, "chat") > 0 for m in models):
                out["reasoning_available"] = True
        if not out["reasoning_available"]:
            out["message"] = ("No reasoning model is available right now. Your data, workspaces and knowledge are all "
                              "still here, and the calculation, matching and checking engines still run; answers that "
                              "need the AI to reason are not given until a model is available again.")
        return out

    def candidates(self, call: Call) -> list[tuple[Provider, dict[str, Any]]]:
        """The models this call may use, best first. Of the local ones that is the model in the settings; another one
        stands in when that one is not installed, or is the one to be avoided and the other is no smaller than a 7B."""
        found: list[tuple[float, Provider, dict[str, Any]]] = []
        for provider in self.providers:
            if not self.permitted(provider, call)[0] or not provider.reachable()[0]:
                continue
            models = provider.models()
            wanted = call.model or local_model()
            chosen = [m for m in models if m["model"] == wanted] if provider.local and not getattr(provider, "_only", "") or call.model else models
            if call.model and not chosen:
                continue
            if chosen and provider.local and call.avoid_model == wanted and not call.model:
                chosen += [m for m in models if m["model"] != wanted and billions(m["model"], str(m.get("parameters") or "")) >= SMALLEST_CHECKER_B]
            for model in chosen or models:
                fit = _role_fit(model, call.role)
                if fit <= 0 or (provider.local and not _fits_memory(model)):
                    continue
                bench = self.benchmarks.get(model["model"], {}).get(call.role)
                score = (bench if bench is not None else fit) * 100 + min(_size_score(model), 15)
                if provider.local and call.prefer_local:
                    score += 1000
                found.append((score, provider, model))
        found.sort(key=lambda x: (x[2]["model"] == call.avoid_model, -x[0]))
        return [(p, m) for _, p, m in found]

    # ------------------------------------------------------------------ calls
    def ask(self, call: Call) -> Reply:
        if call.schema:
            call.options = {**call.options, "schema": call.schema}
            call.json_keys = call.json_keys or tuple(call.schema.get("required", ()))
        options = self.candidates(call)
        if not options:
            raise GatewayError(self.status().get("message") or "No permitted model is available for this task.")
        errors: list[str] = []
        failed: list[Exception] = []
        for provider, model in options[:3]:  # fallback policy: the next suitable model if one fails
            for attempt in range(call.retries + 1):
                start = time.monotonic()
                try:
                    text, usage = provider.chat(model["model"], call.messages if provider.local else outgoing(call),
                                                timeout=call.timeout, json_mode=bool(call.json_keys), options=call.options)
                    chances = usage.pop("chances", [])   # words of the answer: never into the record of calls
                    data = None
                    if call.json_keys:
                        data = parse_json(text)
                        missing = [k for k in call.json_keys if data is None or k not in data]
                        if missing:
                            raise GatewayError(f"structured reply missing {missing}")
                    seconds = time.monotonic() - start
                    self._log(provider, model["model"], call, seconds, "ok", usage)
                    return Reply(text, data, provider.name, model["model"], seconds, usage, chances)
                except NotPermitted as exc:  # asking again changes nothing
                    self._log(provider, model["model"], call, 0.0, "not_permitted", {})
                    errors.append(str(exc))
                    failed += [exc] if provider.local else []
                    break
                except GatewayError as exc:
                    seconds = time.monotonic() - start
                    self._log(provider, model["model"], call, seconds, str(exc), {})
                    errors.append(f"{provider.name}/{model['model']}: {exc}")
                    failed += [exc] if provider.local else []
                    if str(exc) == "rate_limited":
                        time.sleep(min(2 ** attempt, 8))
        every = GatewayError("Every suitable model failed: " + "; ".join(errors[-4:]))
        every.failed = tuple(failed)
        raise every from (failed[-1] if failed else None)

    def _log(self, provider: Provider, model: str, call: Call, seconds: float, outcome: str, usage: dict) -> None:
        note(self.home, {"provider": provider.name, "model": model, "role": call.role, "local": provider.local,
                         "engagement": call.engagement_id, "seconds": round(seconds, 2), "outcome": outcome,
                         **({"checks_work_of": call.avoid_model, "own_work": model == call.avoid_model} if call.avoid_model else {}),
                         "prompt_chars": sum(len(m.get("content") or "") for m in call.messages), **usage})

    # ------------------------------------------------------------------ benchmarks
    def benchmark(self, cases: list[dict[str, Any]], models: list[str] | None = None) -> dict[str, dict[str, float]]:
        """Run identical cases on each local model and store the share each gets right, per role.
        A case: {"role": "extract", "messages": [...], "expect": "substring or regex"}."""
        results: dict[str, dict[str, list[bool]]] = {}
        for provider in self.providers:
            if not provider.local or not provider.reachable()[0]:
                continue
            for model in provider.models():
                if models and model["model"] not in models:
                    continue
                for case in cases:
                    try:
                        text, _ = provider.chat(model["model"], case["messages"], timeout=180, json_mode=False, options={})
                        ok = bool(re.search(case["expect"], text, re.I | re.S))
                    except GatewayError:
                        ok = False
                    results.setdefault(model["model"], {}).setdefault(case["role"], []).append(ok)
        scores = {m: {r: sum(v) / len(v) for r, v in roles.items()} for m, roles in results.items()}
        self.benchmarks.update(scores)
        if self.home:
            (self.home / "model_benchmarks.json").write_text(json.dumps(self.benchmarks, indent=2))
        return scores


def parse_json(text: str) -> dict[str, Any] | None:
    """The first JSON object in a reply, also when it is wrapped in a code fence or prose."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start = text.find("{")
    if start >= 0:
        candidates.append(text[start: text.rfind("}") + 1])
    for chunk in candidates:
        try:
            value = json.loads(chunk)
            if isinstance(value, dict):
                return value
        except ValueError:
            continue
    return None
