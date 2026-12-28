"""Identify a file's format from its content, independently of its name."""

from __future__ import annotations

import csv
import json
import re
import zipfile
from pathlib import Path
from typing import Any

from audit_agent.tools import formats

SAMPLE_BYTES = 65536
FULL_JSON_LIMIT = 20 * 1024 * 1024
TEXT_FORMATS = formats.PLAIN_TEXT
READABLE = frozenset(ext for ext in formats.UPLOAD - formats.of("archive") if not formats.reason(ext))
_MARKED = frozenset({".html", ".rtf"})   # text that says itself what it is
_ALIASES = {".jpeg": ".jpg", ".tiff": ".tif", ".xlsm": ".xlsx", ".htm": ".html"}
_HEADER_LINE = re.compile(r"(?:from|to|cc|subject|date|received|return-path|message-id|mime-version|delivered-to|content-type|x-[\w-]+)\s*:", re.I)
_IMAGES = ((b"\x89PNG\r\n\x1a\n", ".png", "image/png"), (b"\xff\xd8\xff", ".jpg", "image/jpeg"),
           (b"II*\x00", ".tif", "image/tiff"), (b"MM\x00*", ".tif", "image/tiff"), (b"GIF8", ".gif", "image/gif"))
_MIME = {".pdf": "application/pdf", ".csv": "text/csv", ".tsv": "text/tab-separated-values", ".txt": "text/plain",
         ".json": "application/json", ".jsonl": "application/x-ndjson", ".md": "text/markdown", ".html": "text/html", ".htm": "text/html",
         ".rtf": "application/rtf", ".eml": "message/rfc822", ".msg": "application/vnd.ms-outlook",
         ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
         ".xlsm": "application/vnd.ms-excel.sheet.macroEnabled.12",
         ".xlsb": "application/vnd.ms-excel.sheet.binary.macroEnabled.12", ".xls": "application/vnd.ms-excel",
         ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation"}


def _zip_format(path: Path) -> tuple[str, str]:
    try:
        with zipfile.ZipFile(path) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return "corrupt", "The file looks like a compressed Office document but cannot be opened."
    if "xl/workbook.bin" in names:
        return ".xlsb", "Binary Excel workbook"
    if "xl/workbook.xml" in names:
        return (".xlsm", "Macro-enabled Excel workbook") if "xl/vbaProject.bin" in names else (".xlsx", "Excel workbook")
    if "word/document.xml" in names:
        return ".docx", "Word document"
    if "ppt/presentation.xml" in names:
        return ".pptx", "PowerPoint presentation"
    return "zip", "A compressed archive that is not a supported document."


def _ole_format(path: Path) -> tuple[str, str]:
    with path.open("rb") as handle:
        content = handle.read(16 * 1024 * 1024)
    wide = lambda name: name.encode("utf-16-le")
    if wide("__properties_version1.0") in content:   # before the others: a workbook attached to the email is inside it
        return ".msg", "Outlook email"
    if wide("EncryptedPackage") in content:
        return "encrypted", "A password-protected Office document."
    if wide("Workbook") in content or wide("Book") in content:
        return ".xls", "Legacy Excel workbook"
    if wide("WordDocument") in content:
        return ".doc", "Legacy Word document"
    return "ole", "A legacy Office file of an unsupported kind."


def _text_format(path: Path, sample: bytes) -> tuple[str, str] | None:
    if b"\x00" in sample and not sample.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    encoding = "utf-16" if sample.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    text = sample.decode(encoding, errors="replace")
    if text.count("�") > max(2, len(text) // 200):
        return ".txt", "Text in an unrecognised encoding"
    stripped = text.lstrip()
    if stripped.startswith("{\\rtf"):
        return ".rtf", "Rich text"
    if stripped[:1] == "<" and re.search(r"<(?:!doctype\s+html|html|head|body|table)\b", stripped[:4000], re.I):
        return ".html", "Web page"
    if stripped[:1] in "{[" and path.stat().st_size <= FULL_JSON_LIMIT:
        try:
            json.loads(path.read_text(encoding=encoding))
            return ".json", "JSON data"
        except (ValueError, OSError):
            pass
    lines = [line for line in text.splitlines() if line.strip()]
    if len(sample) >= SAMPLE_BYTES:
        lines = lines[:-1]  # the last line may be cut off
    if lines and lines[0].lstrip().startswith("{"):
        try:
            for line in lines[:20]:
                json.loads(line)
            return ".jsonl", "JSON lines data"
        except ValueError:
            pass
    head = text.lstrip().replace("\r\n", "\n").split("\n\n", 1)[0].splitlines()
    if len({m.group().rstrip(" :").casefold() for m in map(_HEADER_LINE.match, head) if m}) >= 3:
        return ".eml", "Email"
    if len(lines) >= 2:
        for delimiter, suffix in (("\t", ".tsv"), (",", ".csv"), (";", ".csv"), ("|", ".csv")):
            try:
                widths = [len(row) for row in csv.reader(lines[:50], delimiter=delimiter)]
            except csv.Error:
                continue
            if widths[0] > 1 and sum(width == widths[0] for width in widths) >= 0.8 * len(widths):
                return suffix, "Delimited table"
    return ".txt", "Plain text"


def detect_format(path: str | Path, declared: str | None = None) -> dict[str, Any]:
    """Describe the file's real format and whether its extension agrees."""
    file_path = Path(path)
    declared = (declared if declared is not None else file_path.suffix).casefold()
    try:
        with file_path.open("rb") as handle:
            sample = handle.read(SAMPLE_BYTES)
        if not sample:
            detected, detail, method = "empty", "The file is empty.", "content"
        elif b"%PDF-" in sample[:1024]:
            detected, detail, method = ".pdf", "PDF document", "signature"
        elif sample.startswith(b"PK\x03\x04"):
            detected, detail = _zip_format(file_path)
            method = "structure"
        elif sample.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
            detected, detail = _ole_format(file_path)
            method = "structure"
        elif sample[:4] == b"RIFF" and sample[8:12] == b"WEBP":
            detected, detail, method = ".webp", "WebP image", "signature"
        elif sample.startswith(b"BM") and b"\x00" in sample[:32]:
            detected, detail, method = ".bmp", "Bitmap image", "signature"
        else:
            image = next((entry for entry in _IMAGES if sample.startswith(entry[0])), None)
            if image:
                detected, detail, method = image[1], "Image", "signature"
            else:
                found = _text_format(file_path, sample)
                detected, detail = found if found else ("binary", "Unrecognised binary content.")
                method = "content"
    except OSError:
        detected, detail, method = "unreadable", "The file could not be read.", "none"

    if declared in TEXT_FORMATS and detected in TEXT_FORMATS and not (detected in _MARKED and _ALIASES.get(declared, declared) != detected and declared != ".md"):
        # Text formats overlap, so a specific declared type is respected unless
        # the content is clearly structured data under a plain-text name.
        matches = True
        effective = declared
    else:
        matches = _ALIASES.get(declared, declared) == _ALIASES.get(detected, detected)
        effective = declared if matches else (detected if detected in READABLE else declared)
    return {"declared": declared, "detected": detected, "effective": effective, "matches_extension": matches,
            "readable": detected in READABLE, "method": method, "detail": detail,
            "mime_type": _MIME.get(effective) or ("image/" + effective[1:] if formats.kind(effective) == "image" else "application/octet-stream")}
