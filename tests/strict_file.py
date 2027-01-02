"""An ordinary Office file written the way Excel, Word and PowerPoint write "Strict Open XML": other format names, shares with a percent sign."""

from __future__ import annotations

import io
import re
import zipfile

_BACK = {b"extended-properties": b"extendedProperties", b"custom-properties": b"customProperties"}


def strict(data: bytes) -> bytes:
    made = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as old, zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as new:
        for part in old.infolist():
            content = old.read(part)
            if part.filename.endswith((".xml", ".rels")):
                content = re.sub(rb"http://schemas\.openxmlformats\.org/(spreadsheetml|wordprocessingml|presentationml|drawingml|officeDocument)/2006((?:/[\w-]+)+)",
                                 lambda m: b"http://purl.oclc.org/ooxml/" + m[1] + b"/".join(_BACK.get(w, w) for w in m[2].split(b"/")), content)
                content = re.sub(rb'(<a:(?:lumMod|lumOff|tint|shade|satMod|alpha) val=")(\d+)000"', rb'\1\2%"', content)
                content = re.sub(rb'(<(?:c:)?gapWidth val=")(\d+)"', rb'\1\2%"', content)
            new.writestr(part.filename, content)
    return made.getvalue()
