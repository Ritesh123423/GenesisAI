"""Word (.docx) writer using only the standard library.

A .docx is a zip of XML parts. This writes the parts Word needs: content types,
relationships, styles, the body, a footer with the draft marker and page number,
and document properties. Tables repeat their header row across pages.
"""

from __future__ import annotations

import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from audit_agent.output.model import clean, limited

W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"'
NS_REL = "http://schemas.openxmlformats.org/package/2006/relationships"
PAGE_WIDTH_TWIPS = 9026  # A4 with 2.54 cm margins


def _t(text: str) -> str:
    return escape(clean(text))


def _run(text: str, bold: bool = False, italic: bool = False, size: int | None = None, color: str | None = None) -> str:
    props = ("<w:b/>" if bold else "") + ("<w:i/>" if italic else "") + (f'<w:color w:val="{color}"/>' if color else "") \
        + (f'<w:sz w:val="{size}"/>' if size else "")
    return f'<w:r>{f"<w:rPr>{props}</w:rPr>" if props else ""}<w:t xml:space="preserve">{_t(text)}</w:t></w:r>'


def _p(text: str = "", style: str | None = None, bold: bool = False, italic: bool = False, shade: str | None = None,
       size: int | None = None, keep_next: bool = False) -> str:
    props = (f'<w:pStyle w:val="{style}"/>' if style else "") + ("<w:keepNext/>" if keep_next else "") \
        + (f'<w:shd w:val="clear" w:color="auto" w:fill="{shade}"/>' if shade else "")
    return f'<w:p>{f"<w:pPr>{props}</w:pPr>" if props else ""}{_run(text, bold, italic, size) if text else ""}</w:p>'


def _cell(text: str, width: int, header: bool = False, bold: bool = False) -> str:
    shade = '<w:shd w:val="clear" w:color="auto" w:fill="1F2937"/>' if header else ""
    run = _run(text, bold=bold or header, size=17, color="FFFFFF" if header else None)
    return (f'<w:tc><w:tcPr><w:tcW w:w="{width}" w:type="dxa"/>{shade}</w:tcPr>'
            f'<w:p><w:pPr><w:spacing w:before="20" w:after="20"/></w:pPr>{run}</w:p></w:tc>')


def _table(block: dict[str, Any]) -> str:
    columns = block["columns"] or [""]
    rows, note = limited(block["rows"], "docx", block.get("full", False))
    weights = block.get("widths") or [1] * len(columns)
    widths = [PAGE_WIDTH_TWIPS * w // sum(weights) for w in weights]
    borders = "".join(f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="BFC5CD"/>'
                      for side in ("top", "left", "bottom", "right", "insideH", "insideV"))
    head = '<w:tr><w:trPr><w:tblHeader/><w:cantSplit/></w:trPr>' + "".join(_cell(c, widths[i], header=True) for i, c in enumerate(columns)) + "</w:tr>"
    body = "".join('<w:tr><w:trPr><w:cantSplit/></w:trPr>' + "".join(
        _cell(clean(row[i]) if i < len(row) else "", widths[i]) for i in range(len(columns))) + "</w:tr>" for row in rows)
    xml = (f'<w:tbl><w:tblPr><w:tblW w:w="{PAGE_WIDTH_TWIPS}" w:type="dxa"/><w:tblBorders>{borders}</w:tblBorders>'
           f'<w:tblLayout w:type="fixed"/><w:tblCellMar><w:left w:w="70" w:type="dxa"/><w:right w:w="70" w:type="dxa"/></w:tblCellMar></w:tblPr>'
           f'<w:tblGrid>{"".join(f"<w:gridCol w:w={chr(34)}{width}{chr(34)}/>" for width in widths)}</w:tblGrid>{head}{body}</w:tbl>')
    out = (_p(block["caption"], bold=True, keep_next=True) if block.get("caption") else "") + xml
    extra = " ".join(x for x in (block.get("note"), note) if x)
    return out + (_p(extra, italic=True, size=17) if extra else _p(""))


def _body(report: dict[str, Any]) -> tuple[str, int]:
    parts = [_p(report["title"], style="Title"), _p(report["status"], bold=True, shade="FDE68A")]
    meta = [["Task", report["task"]], ["Engagement", report["engagement"]], ["Generated", report["generated_at"]],
            ["Requested by", report["requested_by"]]]
    parts.append(_table({"caption": "", "columns": ["Item", "Detail"], "rows": [m for m in meta if clean(m[1])], "note": ""}))
    tables = 1
    for sec in report["sections"]:
        parts.append(_p(sec["heading"], style="Heading1"))
        for block in sec["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                parts.append(_p(block["text"]))
            elif kind == "bullets":
                parts += [_p("• " + item, style="ListParagraph") for item in block["items"]]
            elif kind == "keyvalue":
                parts.append(_table({"caption": "", "columns": ["Item", "Detail"], "rows": block["rows"], "note": ""}))
                tables += 1
            elif kind == "caveat":
                parts.append(_p(block["text"], italic=True, shade="FEF3C7"))
            elif kind == "table":
                parts.append(_table(block))
                tables += 1
    parts.append(_p("Review", style="Heading1"))
    parts.append(_table({"caption": "", "columns": ["Item", "Detail"], "rows": report["review"], "note": ""}))
    tables += 1
    sect = ('<w:sectPr><w:footerReference w:type="default" r:id="rId2"/><w:pgSz w:w="11906" w:h="16838"/>'
            '<w:pgMar w:top="1134" w:right="1440" w:bottom="1134" w:left="1440" w:header="567" w:footer="567" w:gutter="0"/></w:sectPr>')
    return f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {W}><w:body>{"".join(parts)}{sect}</w:body></w:document>', tables


STYLES = f'''<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:styles {W}>
<w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri" w:cs="Calibri"/><w:sz w:val="21"/><w:lang w:val="en-GB"/></w:rPr></w:rPrDefault>
<w:pPrDefault><w:pPr><w:spacing w:after="100" w:line="264" w:lineRule="auto"/></w:pPr></w:pPrDefault></w:docDefaults>
<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/><w:qFormat/></w:style>
<w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:spacing w:after="160"/></w:pPr><w:rPr><w:b/><w:sz w:val="40"/><w:color w:val="1F2937"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:basedOn w:val="Normal"/><w:next w:val="Normal"/><w:qFormat/><w:pPr><w:keepNext/><w:spacing w:before="280" w:after="100"/><w:outlineLvl w:val="0"/></w:pPr><w:rPr><w:b/><w:sz w:val="28"/><w:color w:val="1F2937"/></w:rPr></w:style>
<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/><w:basedOn w:val="Normal"/><w:qFormat/><w:pPr><w:ind w:left="360" w:hanging="240"/><w:spacing w:after="40"/></w:pPr></w:style>
<w:style w:type="paragraph" w:styleId="Footer"><w:name w:val="footer"/><w:basedOn w:val="Normal"/><w:rPr><w:sz w:val="16"/><w:color w:val="6B7280"/></w:rPr></w:style>
</w:styles>'''

FOOTER = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:ftr {W}><w:p><w:pPr><w:pStyle w:val="Footer"/></w:pPr>'
          '<w:r><w:t xml:space="preserve">DRAFT - not reviewed or approved   |   Page </w:t></w:r>'
          '<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> PAGE </w:instrText></w:r>'
          '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>1</w:t></w:r><w:r><w:fldChar w:fldCharType="end"/></w:r></w:p></w:ftr>')


def render_docx(report: dict[str, Any], path: Path) -> dict[str, Any]:
    document, tables = _body(report)
    types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
             '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
             '<Default Extension="xml" ContentType="application/xml"/>'
             '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
             '<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
             '<Override PartName="/word/footer1.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.footer+xml"/>'
             '<Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>')
    rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_REL}">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/></Relationships>')
    doc_rels = (f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="{NS_REL}">'
                '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>'
                '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/footer" Target="footer1.xml"/></Relationships>')
    core = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?><cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" '
            'xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:dcterms="http://purl.org/dc/terms/" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
            f'<dc:title>{_t(report["title"])}</dc:title><dc:creator>GenesisAI (automated draft)</dc:creator></cp:coreProperties>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as package:
        package.writestr("[Content_Types].xml", types)
        package.writestr("_rels/.rels", rels)
        package.writestr("word/document.xml", document)
        package.writestr("word/styles.xml", STYLES)
        package.writestr("word/footer1.xml", FOOTER)
        package.writestr("word/_rels/document.xml.rels", doc_rels)
        package.writestr("docProps/core.xml", core)
    return {"tables": tables}
