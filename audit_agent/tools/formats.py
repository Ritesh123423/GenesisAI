"""Every kind of client file the app takes, in one place.

``KINDS`` is the only list of file endings. Whatever has to know what can be uploaded, what is a table and what is read as text
asks here, so a new format is added once and is then known to the upload, the zip and email openers, the chat and the page.
"""

from __future__ import annotations

import importlib.util
from typing import Any

KINDS: dict[str, str] = {
    ".xlsx": "tabular", ".xlsm": "tabular", ".xlsb": "tabular", ".xls": "tabular",
    ".csv": "tabular", ".tsv": "tabular", ".json": "tabular", ".jsonl": "tabular",
    ".pdf": "document", ".docx": "document", ".txt": "document", ".md": "document",
    ".html": "document", ".htm": "document", ".rtf": "document",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".tif": "image", ".tiff": "image", ".bmp": "image", ".webp": "image",
    ".zip": "archive",
    ".eml": "email", ".msg": "email",
    ".pptx": "presentation",
}
# A format whose reader is an extra package: (package, what to do without it).
NEEDS = {".msg": ("extract_msg", "Outlook .msg files cannot be read here, because the package that reads them (extract_msg) is not installed; "
                                 "please save the email as .eml, or save its attachments, and upload those")}
# Formats people do send and that no reader here opens: the format to save them in.
SAVE_AS = {".doc": ".docx", ".docm": ".docx", ".odt": ".docx", ".pages": ".docx", ".ppt": ".pptx", ".pptm": ".pptx", ".odp": ".pptx",
           ".ods": ".xlsx", ".numbers": ".xlsx", ".rar": ".zip", ".7z": ".zip"}


def of(*kinds: str) -> frozenset[str]:
    """The endings of these kinds."""
    return frozenset(ext for ext, kind in KINDS.items() if kind in kinds)


UPLOAD = frozenset(KINDS)
PROSE = of("document", "image", "email", "presentation")   # read as text, not as a table
CONTAINERS = of("archive", "email")                        # what they hold becomes evidence of its own
# Text files share one alphabet: which of them a file is can only partly be told from its content.
PLAIN_TEXT = frozenset({".csv", ".tsv", ".json", ".jsonl", ".txt", ".md", ".html", ".htm", ".rtf", ".eml"})


def kind(ext: str) -> str:
    return KINDS.get(ext.casefold(), "")


def reason(ext: str) -> str:
    """Why a file with this ending cannot be read, as a phrase; "" when it can."""
    ext = ext.casefold()
    if ext in NEEDS and importlib.util.find_spec(NEEDS[ext][0]) is None:
        return NEEDS[ext][1]
    if ext in KINDS:
        return ""
    if ext in SAVE_AS:
        return f"{ext} files cannot be read; please {'send it' if SAVE_AS[ext] == '.zip' else 'save the file'} as {SAVE_AS[ext]} and upload that"
    return f"{ext or 'a file without an ending'} is not a type of file that can be read"


def refusal(ext: str) -> str:
    """The same as a sentence for the person who uploads it; "" when the file can be read."""
    why = reason(ext)
    if not why:
        return ""
    if ext.casefold() in NEEDS or ext.casefold() in SAVE_AS:
        return why[:1].upper() + why[1:] + "."
    return f"{ext or 'This file type'} is not an accepted evidence format."


def for_page() -> dict[str, Any]:
    """What the upload box of the page needs: the endings to offer, and the message for one that cannot be read."""
    usable = [ext for ext in KINDS if not reason(ext)]
    named = {"tabular": "Excel, CSV and JSON", "document": "PDF, Word (.docx), text, Markdown, HTML and RTF", "presentation": "PowerPoint (.pptx)",
             "email": "emails (" + ", ".join(e for e in usable if KINDS[e] == "email") + ") with their attachments", "image": "pictures and scans", "archive": "ZIP"}
    return {"accepted": [ext[1:] for ext in usable], "refused": {ext[1:]: refusal(ext) for ext in (*NEEDS, *SAVE_AS) if reason(ext)}, "hint": " · ".join(named.values())}
