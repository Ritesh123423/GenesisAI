"""PDF writer in pure Python (standard Helvetica fonts, WinAnsi text, uncompressed streams).

Layout: A4, headings, wrapped paragraphs, bullets, bordered tables whose header row
repeats on each page, and a footer with the draft marker and "page n of N".
Characters outside Windows-1252 are replaced (the rupee sign is written as "INR ").
Line breaks use approximate Helvetica widths, so wrapping is close but not exact.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from audit_agent.output.model import clean, limited

PAGE_W, PAGE_H, MARGIN = 595.0, 842.0, 50.0
_W = {" ": 278, "!": 278, '"': 355, "#": 556, "$": 556, "%": 889, "&": 667, "'": 191, "(": 333, ")": 333, "*": 389, "+": 584,
      ",": 278, "-": 333, ".": 278, "/": 278, ":": 278, ";": 278, "<": 584, "=": 584, ">": 584, "?": 556, "@": 1015,
      "[": 278, "\\": 278, "]": 278, "^": 469, "_": 556, "`": 333, "{": 334, "|": 260, "}": 334, "~": 584}
for _c in "0123456789":
    _W[_c] = 556
for _c, _w in zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", (667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778, 667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611)):
    _W[_c] = _w
for _c, _w in zip("abcdefghijklmnopqrstuvwxyz", (556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556, 556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500)):
    _W[_c] = _w


def _text(value: Any) -> str:
    text = clean(value).replace("₹", "INR ").replace("‑", "-").replace(" ", " ")
    return text.encode("cp1252", errors="replace").decode("cp1252").replace("\n", " ")


def _width(text: str, size: float, bold: bool = False) -> float:
    return sum(_W.get(ch, 600) for ch in text) * size / 1000 * (1.07 if bold else 1.0)


def _wrap(text: str, size: float, max_width: float, bold: bool = False) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}".strip() if current else word
        if _width(candidate, size, bold) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
        while _width(word, size, bold) > max_width and len(word) > 1:  # a long token is broken
            cut = len(word)
            while cut > 1 and _width(word[:cut], size, bold) > max_width:
                cut -= 1
            lines.append(word[:cut])
            word = word[cut:]
        current = word
    lines.append(current)
    return lines or [""]


def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


class _Doc:
    def __init__(self) -> None:
        self.pages: list[list[str]] = [[]]
        self.y = PAGE_H - MARGIN

    def new_page(self) -> None:
        self.pages.append([])
        self.y = PAGE_H - MARGIN

    def need(self, height: float) -> None:
        if self.y - height < MARGIN + 24:
            self.new_page()

    def text(self, x: float, y: float, value: str, size: float = 10, bold: bool = False, italic: bool = False,
             color: tuple[float, float, float] = (0.1, 0.1, 0.15)) -> None:
        font = "F2" if bold else "F3" if italic else "F1"
        self.pages[-1].append(f"BT /{font} {size} Tf {color[0]} {color[1]} {color[2]} rg {x:.1f} {y:.1f} Td ({_esc(value)}) Tj ET")

    def rect(self, x: float, y: float, w: float, h: float, fill: tuple[float, float, float] | None = None, stroke: bool = True) -> None:
        ops = []
        if fill:
            ops.append(f"{fill[0]} {fill[1]} {fill[2]} rg {x:.1f} {y:.1f} {w:.1f} {h:.1f} re f")
        if stroke:
            ops.append(f"0.75 0.78 0.82 RG 0.5 w {x:.1f} {y:.1f} {w:.1f} {h:.1f} re S")
        self.pages[-1].append(" ".join(ops))

    def paragraph(self, value: str, size: float = 10, bold: bool = False, italic: bool = False, indent: float = 0,
                  fill: tuple[float, float, float] | None = None, gap: float = 4) -> None:
        width = PAGE_W - 2 * MARGIN - indent
        lines = _wrap(_text(value), size, width - (8 if fill else 0), bold)
        for line in lines:
            self.need(size * 1.45)
            if fill:
                self.rect(MARGIN + indent, self.y - size * 0.35, width, size * 1.45, fill, stroke=False)
            self.text(MARGIN + indent + (4 if fill else 0), self.y, line, size, bold, italic)
            self.y -= size * 1.45
        self.y -= gap

    def table(self, columns: list[str], rows: list[list[Any]], given: list[int] | None = None) -> None:
        size, pad = 8, 3
        total = PAGE_W - 2 * MARGIN
        texts = [[_text(c) for c in columns]] + [[_text(r[i]) if i < len(r) else "" for i in range(len(columns))] for r in rows]
        weights = [max(8, min(40, max(len(t[i]) for t in texts[:60]))) for i in range(len(columns))]
        weights = given or weights
        widths = [total * w / sum(weights) for w in weights]

        def row_height(cells: list[str], bold: bool) -> tuple[float, list[list[str]]]:
            wrapped = [_wrap(c, size, widths[i] - 2 * pad, bold) for i, c in enumerate(cells)]
            return max(len(w) for w in wrapped) * size * 1.35 + 2 * pad, wrapped

        def draw(cells: list[str], header: bool) -> None:
            height, wrapped = row_height(cells, header)
            if self.y - height < MARGIN + 24:
                self.new_page()
                if not header:
                    draw(texts[0], True)
            x = MARGIN
            for i, lines in enumerate(wrapped):
                self.rect(x, self.y - height, widths[i], height, (0.12, 0.16, 0.22) if header else None)
                for k, line in enumerate(lines):
                    self.text(x + pad, self.y - pad - size * (k + 1) + 1.5, line, size, header,
                              color=(1, 1, 1) if header else (0.1, 0.1, 0.15))
                x += widths[i]
            self.y -= height
        draw(texts[0], True)
        for row in texts[1:]:
            draw(row, False)
        self.y -= 8

    def bytes(self, title: str) -> bytes:
        total = len(self.pages)
        objects: list[bytes] = []
        page_ids = [6 + 2 * i for i in range(total)]
        objects.append(b"<< /Type /Catalog /Pages 2 0 R >>")
        objects.append(f"<< /Type /Pages /Kids [{' '.join(f'{p} 0 R' for p in page_ids)}] /Count {total} >>".encode())
        for base in ("Helvetica", "Helvetica-Bold", "Helvetica-Oblique"):
            objects.append(f"<< /Type /Font /Subtype /Type1 /BaseFont /{base} /Encoding /WinAnsiEncoding >>".encode())
        objects.append(f"<< /Title ({_esc(_text(title))}) /Producer (GenesisAI) >>".encode())  # object 6 shifted below
        # object numbering: 1 catalog, 2 pages, 3-5 fonts, 6.. page/content pairs, last = info
        objects.pop()
        info_id = 6 + 2 * total
        for number, ops in enumerate(self.pages, 1):
            footer = f"BT /F1 8 Tf 0.4 0.4 0.45 rg {MARGIN:.0f} 28 Td ({_esc('DRAFT - not reviewed or approved   |   Page %d of %d' % (number, total))}) Tj ET"
            stream = ("\n".join(ops + [footer])).encode("cp1252", errors="replace")
            objects.append(f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 {PAGE_W:.0f} {PAGE_H:.0f}] /Contents {page_ids[number - 1] + 1} 0 R "
                           f"/Resources << /Font << /F1 3 0 R /F2 4 0 R /F3 5 0 R >> >> >>".encode() + b" >>")
            objects.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
        objects.append(f"<< /Title ({_esc(_text(title))}) /Producer (GenesisAI) >>".encode())
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
        xref = len(out)
        out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
        for offset in offsets:
            out += f"{offset:010d} 00000 n \n".encode()
        out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R /Info {info_id} 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
        return bytes(out)


def render_pdf(report: dict[str, Any], path: Path) -> dict[str, Any]:
    doc = _Doc()
    doc.paragraph(report["title"], 18, bold=True, gap=6)
    doc.paragraph(report["status"], 10, bold=True, fill=(0.99, 0.9, 0.54), gap=8)
    for label, value in (("Task", report["task"]), ("Engagement", report["engagement"]), ("Generated", report["generated_at"]),
                         ("Requested by", report["requested_by"])):
        if clean(value):
            doc.paragraph(f"{label}: {value}", 9, gap=1)
    doc.y -= 8
    tables = 0
    for sec in report["sections"]:
        doc.need(40)
        doc.paragraph(sec["heading"], 13, bold=True, gap=4)
        for block in sec["blocks"]:
            kind = block["type"]
            if kind == "paragraph":
                doc.paragraph(block["text"])
            elif kind == "bullets":
                for item in block["items"]:
                    doc.paragraph("- " + item, 10, indent=10, gap=1)
                doc.y -= 4
            elif kind == "keyvalue":
                doc.table(["Item", "Detail"], block["rows"])
                tables += 1
            elif kind == "caveat":
                doc.paragraph(block["text"], 9, italic=True, fill=(0.99, 0.95, 0.78), gap=6)
            elif kind == "table":
                rows, note = limited(block["rows"], "pdf", block.get("full", False))
                if block.get("caption"):
                    doc.need(30)
                    doc.paragraph(block["caption"], 10, bold=True, gap=2)
                doc.table(block["columns"], rows, block.get("widths"))
                tables += 1
                if block.get("note") or note:
                    doc.paragraph(" ".join(x for x in (block.get("note"), note) if x), 8, italic=True)
    doc.need(60)
    doc.paragraph("Review", 13, bold=True, gap=4)
    doc.table(["Item", "Detail"], report["review"])
    path.write_bytes(doc.bytes(report["title"]))
    return {"pages": len(doc.pages), "tables": tables + 1}
