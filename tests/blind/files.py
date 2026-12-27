"""Small writers for client files used by the blind cases."""

from __future__ import annotations

import zipfile
from pathlib import Path
from xml.sax.saxutils import escape


def docx(path: Path, paragraphs: list[str]) -> None:
    """A minimal Word document: one paragraph per item; a leading "# " makes a heading."""
    body = []
    for p in paragraphs:
        style = '<w:pPr><w:pStyle w:val="Heading1"/></w:pPr>' if p.startswith("# ") else ""
        body.append(f'<w:p>{style}<w:r><w:t xml:space="preserve">{escape(p.removeprefix("# "))}</w:t></w:r></w:p>')
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.'
                   'relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" '
                   'ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>')
        z.writestr("_rels/.rels", '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/'
                   'package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                   'relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        z.writestr("word/document.xml", f'<?xml version="1.0" encoding="UTF-8"?><w:document {ns}><w:body>{"".join(body)}</w:body></w:document>')
