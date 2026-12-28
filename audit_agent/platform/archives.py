"""Reads the files out of a client's zip and the attachments out of an email, in memory and on this computer only.

Nothing is ever written under a name taken from the archive: a member is handed back as bytes with a plain file name, and the
evidence service stores it like any other upload. What cannot be used is named with its reason, never dropped in silence.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial

from audit_agent.tools import formats

MAX_MEMBERS = 200                          # files in one archive
MAX_MEMBER_BYTES = 40 * 1024 * 1024        # one file, unpacked (the limit of an ordinary upload)
MAX_TOTAL_BYTES = 200 * 1024 * 1024        # everything, unpacked
MAX_DEPTH = 3                              # a zip in an email in a zip
_SYSTEM = re.compile(r"(?:^|/)(?:__MACOSX/|\.DS_Store$|Thumbs\.db$|desktop\.ini$|~\$|\._)", re.I)


@dataclass
class Unpacked:
    files: list[tuple[str, str, bytes]] = field(default_factory=list)   # (plain name, path inside the archive, content)
    left_out: list[tuple[str, str]] = field(default_factory=list)       # (path inside the archive, reason)


@dataclass
class Room:
    """What may still be taken out of one upload, however its zips and emails are packed into each other."""
    files: int = field(default_factory=lambda: MAX_MEMBERS)
    size: int = field(default_factory=lambda: MAX_TOTAL_BYTES)
    depth: int = 0


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, most: int) -> bytes | None:
    """The content, or None when it is longer than ``most``: the size is counted while reading, not taken from the archive's word."""
    out = io.BytesIO()
    with archive.open(info) as source:
        while chunk := source.read(1 << 20):
            if out.tell() + len(chunk) > most:
                return None
            out.write(chunk)
    return out.getvalue()


def _within(content: bytes, most: int) -> bytes | None:
    return content if len(content) <= most else None


def _take(out: Unpacked, shown: str, name: str, allowed: frozenset[str], room: Room, what: str, read: Callable[[int], bytes | None]) -> None:
    """One file of a zip or an email: kept, or named with the reason it is not."""
    suffix = "." + name.rsplit(".", 1)[1].lower() if "." in name else ""
    if formats.reason(suffix):
        out.left_out.append((shown, formats.reason(suffix)))
        return
    if suffix not in allowed:
        out.left_out.append((shown, f"it is {'an email inside several other files' if formats.kind(suffix) == 'email' else 'an archive inside the archive'}; please upload it on its own"))
        return
    try:
        content = read(min(MAX_MEMBER_BYTES, room.size))
    except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, OSError, EOFError):
        out.left_out.append((shown, "it is damaged and could not be unpacked"))
        return
    if content is None:
        if room.size < MAX_MEMBER_BYTES:
            raise ValueError(f"Unpacked, the {what} is larger than {MAX_TOTAL_BYTES // 1048576} MB.")
        out.left_out.append((shown, f"it is larger than {MAX_MEMBER_BYTES // 1048576} MB"))
    elif not content:
        out.left_out.append((shown, "it is empty"))
    else:
        room.size -= len(content)
        room.files -= 1
        out.files.append((name, shown, content))


def attachments(files: list[tuple[str, bytes]], allowed: frozenset[str], room: Room) -> Unpacked:
    """The attachments of an email that can be used as evidence, under the rules and limits of a zip."""
    if len(files) > room.files:
        raise ValueError(f"The email holds {len(files)} files; at most {MAX_MEMBERS} can be taken out of one upload.")
    out = Unpacked()
    used: set[str] = set()
    for name, content in files:
        stem, dot, ending = name.rpartition(".")
        n, called = 1, name
        while called.casefold() in used:   # two attachments of one name
            n += 1
            called = f"{stem} ({n}).{ending}" if dot else f"{name} ({n})"
        used.add(called.casefold())
        _take(out, called, called, allowed, room, "email", partial(_within, content))
    return out


def unpack(raw: bytes, allowed: frozenset[str], room: Room | None = None) -> Unpacked:
    """The files of an archive that can be used as evidence. ValueError when it is not a readable zip or is too large as a whole."""
    room = room or Room()
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ValueError("This is not a readable zip file.") from exc
    out = Unpacked()
    with archive:
        infos = [(i, i.filename.replace("\\", "/")) for i in archive.infolist()]
        infos = [(i, path) for i, path in infos if not path.endswith("/") and not _SYSTEM.search(path)]
        if len(infos) > room.files:
            raise ValueError(f"The zip holds {len(infos)} files; at most {MAX_MEMBERS} can be unpacked at once.")
        used: set[str] = set()
        for info, path in infos:
            parts = [p for p in path.split("/") if p and p not in (".", "..")]
            shown = "/".join(parts) or "(no name)"
            name = parts[-1] if parts else ""
            if info.flag_bits & 0x1:
                out.left_out.append((shown, "it is protected with a password"))
                continue
            if name.casefold() in used and len(parts) > 1:   # "April/ledger.xlsx" and "May/ledger.xlsx"
                name = f"{parts[-2]}_{name}"
            kept = len(out.files)
            _take(out, shown, name, allowed, room, "zip", partial(_read, archive, info))
            if len(out.files) > kept:
                used.add(name.casefold())
    return out
