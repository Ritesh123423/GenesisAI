"""Excel, Word and PowerPoint can save a file as "Strict Open XML": the same parts under other format names, and dates written out instead of numbered.

The libraries that read Office files know only the ordinary form. :func:`readable` gives such a file in the ordinary form, in memory; any other file is given back
as it is. The file itself is never changed: a client's original stays what it was."""

from __future__ import annotations

import datetime as dt
import io
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any

ENDINGS = frozenset({".xlsx", ".xlsm", ".docx", ".pptx"})
MOST = 250 * 1024 * 1024                     # unpacked, as the readers allow
_STRICT = b"http://purl.oclc.org/ooxml/"
_NAME = re.compile(rb"http://purl\.oclc\.org/ooxml/(\w+)((?:/\w+)*)")
_RENAMED = {b"extendedProperties": b"extended-properties", b"customProperties": b"custom-properties"}
_CELL = re.compile(rb"""<((?:\w+:)?)c\b([^<>]*?)\st=["']d["']([^<>]*?)(?<!/)>(.*?)</\1c>""", re.S)
_VALUE = re.compile(rb"(<(?:\w+:)?v>)([^<]*)(</)")
_SHARE = re.compile(rb"""(\s(?!name|descr|title)\w+=["'])(-?\d+(?:\.\d+)?)%(["'])""")
_WHOLE = re.compile(rb"""(<(?:\w+:)?(?:gapWidth|gapDepth|overlap|holeSize|hPercent|depthPercent|bubbleScale|secondPieSize|lblOffset|thickness)\b[^<>]*?["']-?\d+(?:\.\d+)?)%""")


def is_strict(path: str | Path) -> bool:
    try:
        with zipfile.ZipFile(path) as package:
            return _STRICT in package.read("_rels/.rels")
    except (OSError, KeyError, zipfile.BadZipFile, NotImplementedError, RuntimeError):
        return False                         # not one of these files: its own reader says what is wrong with it


def readable(path: str | Path) -> str | io.BytesIO:
    """What a library is to open: the path, or the same file in the ordinary form."""
    if Path(path).suffix.lower() not in ENDINGS or not is_strict(path):
        return str(path)
    made = io.BytesIO()
    with zipfile.ZipFile(path) as package, zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as new:
        if sum(part.file_size for part in package.infolist()) > MOST:
            raise ValueError("The file's uncompressed contents exceed the reading limit.")
        book = package.read("xl/workbook.xml") if "xl/workbook.xml" in package.namelist() else b""
        first = dt.datetime(1904, 1, 1) if re.search(rb"""\bdate1904=["'](?:1|true)["']""", book) else dt.datetime(1899, 12, 30)
        for part in package.infolist():
            content = package.read(part)
            if part.filename.endswith((".xml", ".rels")):
                content = _ordinary(content, first)
            new.writestr(part.filename, content)
    made.seek(0)
    return made


def copy(source: str | Path, destination: str | Path) -> None:
    """A working copy of a file, in the form every reader knows."""
    try:
        content = readable(source)
    except Exception:                        # a damaged one is copied as it is; who opens it says so
        content = str(source)
    if isinstance(content, str):
        shutil.copyfile(source, destination)
    else:
        Path(destination).write_bytes(content.getvalue())


def book(path: str | Path, **how: Any) -> Any:
    """A workbook for its values. One whose drawings or styles the library stumbles over still gives its cells."""
    from openpyxl import load_workbook
    content = readable(path)
    try:
        return load_workbook(content, **how)
    except Exception:
        if how.get("read_only"):
            raise
        if isinstance(content, io.BytesIO):
            content.seek(0)
        return load_workbook(content, **how, read_only=True)


def trouble(path: str | Path) -> str:
    """Why an Excel, Word or PowerPoint file cannot be opened, and what the user can do about it; empty when it opens."""
    from audit_agent.tools import formats, format_detection, parser
    path, suffix = Path(path), Path(path).suffix.lower()
    try:
        if suffix in (".xlsx", ".xlsm"):
            book(path, read_only=True, data_only=True).close()
        elif suffix in (".xls", ".xlsb"):
            held = (parser._load_xls_workbook if suffix == ".xls" else parser._load_xlsb_workbook)(str(path))
            if isinstance(held, dict):
                raise ValueError(held.get("error"))
        elif suffix == ".docx":
            with zipfile.ZipFile(path) as package:
                package.read("word/document.xml")
        elif suffix == ".pptx":
            from pptx import Presentation
            Presentation(readable(path))
        return ""
    except Exception as problem:
        found = str(format_detection.detect_format(path, suffix)["detected"])
        why = formats.reason(found) if found in formats.SAVE_AS else ""
        if found == "encrypted":
            why = "it is protected with a password. Open it, take the password off, save it and attach it again"
        return "it could not be opened" + (f": {why}" if why else f" ({type(problem).__name__}), it may be damaged. Open it in its own program, save it again as a new {suffix} file and attach that one")


def _ordinary(content: bytes, first: dt.datetime) -> bytes:
    content = _NAME.sub(_name, content).replace(b'conformance="strict"', b"")
    content = _CELL.sub(lambda m: _dated(m, first), content)
    return _SHARE.sub(lambda m: m[1] + b"%d" % round(float(m[2]) * 1000) + m[3], _WHOLE.sub(rb"\1", content)) if b"drawingml" in content else content


def _name(found: re.Match[bytes]) -> bytes:
    rest = b"/".join(_RENAMED.get(word, word) for word in found[2].split(b"/"))
    return b"http://schemas.openxmlformats.org/" + found[1] + b"/2006" + rest


def _dated(found: re.Match[bytes], first: dt.datetime) -> bytes:
    """A cell with its date or time as the number an ordinary workbook holds; its own number format still shows it as a date."""
    value = _VALUE.search(found[4])
    number = _number(value[2].decode("ascii", "replace").strip(), first) if value else None
    if value is None or number is None:
        return found[0]
    inside = found[4][:value.start()] + value[1] + repr(number).encode() + value[3] + found[4][value.end():]
    return b"<" + found[1] + b"c" + found[2] + found[3] + b">" + inside + b"</" + found[1] + b"c>"


def _number(written: str, first: dt.datetime) -> float | int | None:
    try:
        if re.match(r"T?\d\d?:", written):
            time = dt.time.fromisoformat(written.lstrip("T").rstrip("Z"))
            return (time.hour * 3600 + time.minute * 60 + time.second + time.microsecond / 1e6) / 86400
        days = (dt.datetime.fromisoformat(written.rstrip("Z")) - first) / dt.timedelta(days=1)
    except ValueError:
        return None
    if first.year == 1899 and days < 61:
        days -= 1                            # the 29th of February 1900, which Excel counts
    return int(days) if days == int(days) else days
