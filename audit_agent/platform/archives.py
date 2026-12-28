"""Reads the files out of a client's zip, in memory and on this computer only.

Nothing is ever written under a name taken from the archive: a member is handed back as bytes with a plain file name, and the
evidence service stores it like any other upload. What cannot be used is named with its reason, never dropped in silence.
"""

from __future__ import annotations

import io
import re
import zipfile
import zlib
from dataclasses import dataclass, field

MAX_MEMBERS = 200                          # files in one archive
MAX_MEMBER_BYTES = 40 * 1024 * 1024        # one file, unpacked (the limit of an ordinary upload)
MAX_TOTAL_BYTES = 200 * 1024 * 1024        # everything, unpacked
_SYSTEM = re.compile(r"(?:^|/)(?:__MACOSX/|\.DS_Store$|Thumbs\.db$|desktop\.ini$|~\$|\._)", re.I)


@dataclass
class Unpacked:
    files: list[tuple[str, str, bytes]] = field(default_factory=list)   # (plain name, path inside the archive, content)
    left_out: list[tuple[str, str]] = field(default_factory=list)       # (path inside the archive, reason)


def _read(archive: zipfile.ZipFile, info: zipfile.ZipInfo, most: int) -> bytes | None:
    """The content, or None when it is longer than ``most``: the size is counted while reading, not taken from the archive's word."""
    out = io.BytesIO()
    with archive.open(info) as source:
        while chunk := source.read(1 << 20):
            if out.tell() + len(chunk) > most:
                return None
            out.write(chunk)
    return out.getvalue()


def unpack(raw: bytes, allowed: set[str]) -> Unpacked:
    """The files of an archive that can be used as evidence. ValueError when it is not a readable zip or is too large as a whole."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        raise ValueError("This is not a readable zip file.") from exc
    out, total = Unpacked(), 0
    with archive:
        infos = [(i, i.filename.replace("\\", "/")) for i in archive.infolist()]
        infos = [(i, path) for i, path in infos if not path.endswith("/") and not _SYSTEM.search(path)]
        if len(infos) > MAX_MEMBERS:
            raise ValueError(f"The zip holds {len(infos)} files; at most {MAX_MEMBERS} can be unpacked at once.")
        used: dict[str, int] = {}
        for info, path in infos:
            parts = [p for p in path.split("/") if p and p not in (".", "..")]
            shown = "/".join(parts) or "(no name)"
            name = parts[-1] if parts else ""
            suffix = "." + name.rsplit(".", 1)[1].lower() if "." in name else ""
            if info.flag_bits & 0x1:
                out.left_out.append((shown, "it is protected with a password"))
            elif suffix in (".zip", ".rar", ".7z", ".gz", ".tar"):
                out.left_out.append((shown, "it is an archive inside the archive; please upload it on its own"))
            elif suffix not in allowed:
                out.left_out.append((shown, f"{suffix or 'a file without an ending'} is not a type of file that can be read"))
            else:
                try:
                    content = _read(archive, info, min(MAX_MEMBER_BYTES, MAX_TOTAL_BYTES - total))
                except (zipfile.BadZipFile, zlib.error, NotImplementedError, RuntimeError, OSError, EOFError):
                    out.left_out.append((shown, "it is damaged and could not be unpacked"))
                    continue
                if content is None:
                    if total + MAX_MEMBER_BYTES > MAX_TOTAL_BYTES:
                        raise ValueError(f"Unpacked, the zip is larger than {MAX_TOTAL_BYTES // 1048576} MB.")
                    out.left_out.append((shown, f"it is larger than {MAX_MEMBER_BYTES // 1048576} MB"))
                elif not content:
                    out.left_out.append((shown, "it is empty"))
                else:
                    total += len(content)
                    if name.casefold() in used and len(parts) > 1:   # "April/ledger.xlsx" and "May/ledger.xlsx"
                        name = f"{parts[-2]}_{name}"
                    used[name.casefold()] = 1
                    out.files.append((name, shown, content))
    return out
