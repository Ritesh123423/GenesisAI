"""PDF reading and audit field extraction tools.

Supports `pdfplumber`, `pypdf`, `pdftotext` CLI, and a pure-Python fallback
so PDFs can be inspected even in minimal environments without third-party PDF libs.
"""

from __future__ import annotations

import calendar
import re
import shutil
import subprocess
import sys
import tempfile
import zlib
import csv
import io
from pathlib import Path
from typing import Any

from audit_agent.tools import formats
from audit_agent.tools.document_classifier import classify_document


SHORT_PAGE = 40          # a page with fewer characters may be a picture: OCR looks at it
TEXT_LIMIT = 100_000     # characters of a document that are shown and handed on


def shortened(text: str) -> dict[str, Any]:
    """The text of a document as far as it is handed on, whether it was cut, and the words that say so."""
    cut = len(text) > TEXT_LIMIT
    return {"full_text": text[:TEXT_LIMIT], "text_truncated": cut,
            "warnings": [f"Only the first {TEXT_LIMIT:,} of {len(text):,} characters of the text are included. The rest is not covered by this result."] if cut else []}


def pages_note(read: dict[str, Any]) -> list[str]:
    """The words for the pages nobody could read, if there are any."""
    pages = read.get("pages_not_read") or []
    if not pages:
        return []
    pictures = {p.get("page") for p in read.get("pages") or [] if isinstance(p, dict) and p.get("pictures")}
    why = "could not be read" if not pictures.issuperset(pages) else "is a picture without readable text" if len(pages) == 1 else "are pictures without readable text"
    return [f"Page {', '.join(map(str, pages[:20]))}{' and more' if len(pages) > 20 else ''} {why}."]


def used_ocr(read: dict[str, Any]) -> bool:
    """Whether any page of a document was read from its picture."""
    return read.get("engine") == "tesseract_ocr" or bool(read.get("ocr_pages"))


def _which(name: str) -> str | None:
    """Find a local tool on PATH, then beside the running Python environment.

    The server is often started by full path without activating its virtualenv, which
    leaves tools linked into the virtualenv off PATH and silently disables OCR.
    """
    return shutil.which(name) or shutil.which(name, path=str(Path(sys.prefix).resolve() / "bin"))


def _extract_with_pdfplumber(path: Path, pages: list[int] | None, extract_tables: bool) -> dict[str, Any]:
    import pdfplumber  # type: ignore[import-not-found]

    page_texts: list[dict[str, Any]] = []
    tables: list[dict[str, Any]] = []
    with pdfplumber.open(str(path)) as pdf:
        total_pages = len(pdf.pages)
        target_indices = [p - 1 for p in pages if 1 <= p <= total_pages] if pages else list(range(total_pages))
        for idx in target_indices:
            page = pdf.pages[idx]
            text = page.extract_text() or ""
            drawn = {} if len(text.strip()) >= SHORT_PAGE else {"pictures": len(page.images), "blank": not text.strip() and not any(page.objects.values()) and not page.annots}
            page_texts.append({"page": idx + 1, "text": text, **drawn})
            if extract_tables:
                found_tables = []
                try:
                    found_tables = page.find_tables() or []
                except Exception:
                    found_tables = []
                if found_tables:
                    for t_idx, table in enumerate(found_tables):
                        bbox = getattr(table, "bbox", None)
                        tables.append({"page": idx + 1, "table_index": t_idx, "rows": table.extract() or [],
                                       "bbox": ({"x0": float(bbox[0]), "top": float(bbox[1]),
                                                 "x1": float(bbox[2]), "bottom": float(bbox[3])}
                                                if bbox and len(bbox) == 4 else None)})
                else:
                    for t_idx, table in enumerate(page.extract_tables() or []):
                        tables.append({"page": idx + 1, "table_index": t_idx, "rows": table, "bbox": None})
    return {
        "engine": "pdfplumber",
        "total_pages": total_pages,
        "pages": page_texts,
        "tables": tables,
        "full_text": "\n\n".join(p["text"] for p in page_texts),
    }


def _extract_with_pypdf(path: Path, pages: list[int] | None) -> dict[str, Any]:
    from pypdf import PdfReader  # type: ignore[import-not-found]

    reader = PdfReader(str(path))
    total_pages = len(reader.pages)
    target_indices = [p - 1 for p in pages if 1 <= p <= total_pages] if pages else list(range(total_pages))
    page_texts: list[dict[str, Any]] = []
    for idx in target_indices:
        text = reader.pages[idx].extract_text() or ""
        page_texts.append({"page": idx + 1, "text": text})
    return {
        "engine": "pypdf",
        "total_pages": total_pages,
        "pages": page_texts,
        "tables": [],
        "full_text": "\n\n".join(p["text"] for p in page_texts),
    }


def _extract_with_pdftotext(path: Path) -> dict[str, Any] | None:
    binary = _which("pdftotext")
    if not binary:
        return None
    proc = subprocess.run([binary, "-layout", str(path), "-"], capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        return None
    raw_pages = [p.strip() for p in proc.stdout.removesuffix("\x0c").split("\x0c")]      # an empty page keeps its number
    pages = [{"page": i + 1, "text": text} for i, text in enumerate(raw_pages)]
    return {
        "engine": "pdftotext",
        "total_pages": len(pages) or 1,
        "pages": pages,
        "tables": [],
        "full_text": proc.stdout.strip(),
    }


def _unescape_pdf_string(raw: bytes) -> str:
    text = raw.decode("latin-1", errors="replace")
    text = text.replace("\\(", "(").replace("\\)", ")").replace("\\\\", "\\")
    text = text.replace("\\n", "\n").replace("\\r", "\r").replace("\\t", "\t")
    return text


def _extract_pure_python(path: Path) -> dict[str, Any]:
    """Best-effort pure-Python PDF text extractor for uncompressed or FlateDecode streams."""
    data = path.read_bytes()
    streams = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", data, flags=re.DOTALL)
    extracted_chunks: list[str] = []

    for stream in streams:
        decoded = stream
        try:
            decoded = zlib.decompress(stream)
        except zlib.error:
            pass

        # Extract literal strings inside Tj / TJ operators
        for match in re.finditer(rb"\(([^()]*)\)\s*Tj", decoded):
            extracted_chunks.append(_unescape_pdf_string(match.group(1)))
        for tj_array in re.finditer(rb"\[(.*?)\]\s*TJ", decoded, flags=re.DOTALL):
            parts = re.findall(rb"\(([^()]*)\)", tj_array.group(1))
            if parts:
                extracted_chunks.append("".join(_unescape_pdf_string(p) for p in parts))

    full_text = "\n".join(chunk.strip() for chunk in extracted_chunks if chunk.strip())
    return {
        "engine": "pure_python_fallback",
        "total_pages": max(1, len(re.findall(rb"/Type\s*/Page\b", data))),
        "pages": [{"page": 1, "text": full_text}],
        "tables": [],
        "full_text": full_text,
    }


def _extract_with_ocr(path: Path, pages: list[int] | None = None) -> dict[str, Any] | None:
    """OCR scanned PDF pages with local Poppler + Tesseract command line tools.

    This optional path has no Python package dependency. If either executable is
    missing, callers keep the normal text extraction result and can report that
    OCR was unavailable.
    """
    pdftoppm = _which("pdftoppm") or _which("pdftocairo")
    tesseract = _which("tesseract")
    if not pdftoppm or not tesseract:
        return None
    try:
        info = subprocess.run([_which("pdfinfo"), str(path)], capture_output=True, text=True,
                              check=False, timeout=15) if _which("pdfinfo") else None
        page_match = re.search(r"^Pages:\s+(\d+)", info.stdout, flags=re.MULTILINE) if info else None
        total_pages = int(page_match.group(1)) if page_match else 0
        requested = sorted(set(p for p in (pages or []) if p > 0)) if pages else []
        if not requested:
            requested = list(range(1, total_pages + 1)) if total_pages else [1]
        page_texts: list[dict[str, Any]] = []
        tables: list[dict[str, Any]] = []
        with tempfile.TemporaryDirectory(prefix="genesisai_ocr_") as tmp:
            for page_num in requested:
                prefix = Path(tmp) / f"page_{page_num}"
                render_cmd = [pdftoppm, "-f", str(page_num), "-l", str(page_num), "-png", "-r", "250", "-singlefile", str(path), str(prefix)]
                rendered = subprocess.run(render_cmd, capture_output=True, text=True, check=False, timeout=90)
                image_path = prefix.with_suffix(".png")
                if rendered.returncode != 0 or not image_path.exists():
                    continue
                ocr = subprocess.run([tesseract, str(image_path), "stdout", "-l", "eng", "--psm", "3",
                                     "-c", "preserve_interword_spaces=1", "tsv"],
                                     capture_output=True, text=True, check=False, timeout=120)
                if ocr.returncode == 0:
                    lines = _tesseract_tsv_to_lines(ocr.stdout)
                    page_texts.append({"page": page_num, "text": "\n".join(x["text"] for x in lines),
                                       "ocr_lines": lines})
                    tables += _ocr_tables(lines, page_num)
        if not page_texts:
            return None
        return {"engine": "tesseract_ocr", "total_pages": total_pages or len(page_texts),
                "pages": page_texts, "tables": tables,
                "full_text": "\n\n".join(p["text"] for p in page_texts)}
    except (OSError, subprocess.TimeoutExpired):
        return None



# --------------------------------------------------------------------------- #
# Confidence scoring
# --------------------------------------------------------------------------- #
# Two sources of a read confidence:
#   * OCR gives a real per-word confidence (Tesseract `conf`), which we weight
#     by word length so a confident long word counts for more than a confident
#     "a". That is the ground truth for scanned pages.
#   * Text-native extraction (pdfplumber / pdftotext / pure-python) has no
#     engine confidence, so we judge the *text quality*: a clean extraction is
#     mostly real words with sensible spacing; a failed extraction is noise.
# `read_pdf` uses these to decide whether OCR would do better, and to report an
# honest overall confidence rather than implying every parse succeeded.

_WORD_RE = re.compile(r"[A-Za-z]{2,}")


def _text_quality(text: str) -> dict[str, Any]:
    """Judge how clean an extracted text looks, 0..1, with the signals used."""
    body = (text or "").strip()
    chars = len(body)
    if chars == 0:
        return {"score": 0.0, "chars": 0, "word_tokens": 0, "reason": "no text extracted"}

    letters = sum(c.isalpha() for c in body)
    printable = sum(c.isprintable() or c in "\n\t" for c in body)
    alpha_ratio = letters / chars
    printable_ratio = printable / chars

    words = _WORD_RE.findall(body)
    word_tokens = len(words)
    # Real prose has average word length ~4-6; garbage trends very short or very long.
    avg_len = (sum(len(w) for w in words) / word_tokens) if word_tokens else 0.0
    length_ok = 1.0 if 3.0 <= avg_len <= 9.0 else max(0.2, 1.0 - abs(avg_len - 6.0) / 8.0)
    # Fraction of the text that is inside recognisable words.
    coverage = min(1.0, sum(len(w) for w in words) / chars)

    # Saturating signal on having a reasonable amount of text at all.
    volume = 1.0 - pow(2.718281828, -chars / 400.0)

    score = (0.35 * alpha_ratio + 0.20 * printable_ratio + 0.20 * coverage
             + 0.15 * length_ok + 0.10 * volume)
    return {
        "score": round(max(0.0, min(1.0, score)), 3),
        "chars": chars,
        "word_tokens": word_tokens,
        "alpha_ratio": round(alpha_ratio, 3),
        "avg_word_length": round(avg_len, 2),
    }


def _ocr_confidence(result: dict[str, Any]) -> float | None:
    """Aggregate Tesseract per-word confidence, length-weighted, 0..1."""
    total_w = 0.0
    acc = 0.0
    for page in result.get("pages", []):
        for line in page.get("ocr_lines", []):
            for word in line.get("words", []):
                conf = float(word.get("confidence", 0) or 0)
                if conf < 0:  # Tesseract uses -1 for non-text blocks
                    continue
                weight = max(1, len(word.get("text", "")))
                acc += (conf / 100.0) * weight
                total_w += weight
    if total_w == 0:
        return None
    return round(acc / total_w, 3)


def _extraction_confidence(result: dict[str, Any]) -> dict[str, Any]:
    """Confidence that the text in `result` is a faithful read of the PDF."""
    engine = result.get("engine", "")
    text = result.get("full_text", "")
    quality = _text_quality(text)

    if engine == "tesseract_ocr":
        ocr = _ocr_confidence(result)
        # Blend the engine's own confidence with text quality; if OCR reports
        # nothing usable, fall back to quality alone.
        base = ocr if ocr is not None else quality["score"]
        score = round(0.7 * base + 0.3 * quality["score"], 3)
        method = "ocr_word_confidence"
    else:
        # Text-native engines are reliable *when they return clean text*; the
        # pure-python fallback is least trustworthy, so cap it.
        engine_ceiling = {
            "pdfplumber": 1.0, "pdftotext": 0.98, "pypdf": 0.97,
            "pure_python_fallback": 0.75,
        }.get(engine, 0.9)
        score = round(quality["score"] * engine_ceiling, 3)
        method = "text_quality"
        if result.get("ocr_pages") and (ocr := _ocr_confidence(result)) is not None:      # no surer than its scanned pages
            score, method = min(score, round(0.7 * ocr + 0.3 * quality["score"], 3)), "text_quality_and_ocr"

    return {"score": score, "method": method, "quality": quality,
            "ocr_mean_word_confidence": _ocr_confidence(result) if used_ocr(result) else None}


# --------------------------------------------------------------------------- #
# Dates and amounts
# --------------------------------------------------------------------------- #
_MONTHS = "|".join(sorted({*calendar.month_name[1:], *calendar.month_abbr[1:], "Sept"}, key=len, reverse=True))
DATE = (r"(?:\d{4}-\d{2}-\d{2}|\d{1,2}/\d{1,2}/\d{2,4}|\d{1,2}\.\d{1,2}\.\d{4}|\d{1,2}-\d{1,2}-\d{4}"
        rf"|\d{{1,2}}-(?:{_MONTHS})-(?:\d{{4}}|\d{{2}})|\d{{1,2}}(?:st|nd|rd|th)?[ .](?:{_MONTHS})[ .,]{{1,2}}\d{{4}})")
WHOLE = r"(?:\d{1,3}(?:(?:,\d{2})*,\d{3}|(?:,\d{3})+)|\d+)"                  # 1,25,00,000 and 125,000,000 and 125000000
CURRENCY = r"(?:(?<![^\W\d_])(?:Rs|INR|USD|EUR|GBP)\.?|[₹$€£])"
_DATE = re.compile(rf"(?<!\d)(?<!\d\.){DATE}(?!\d)(?!\.\d)", re.I)
_AMOUNT = re.compile(rf"(?:(?P<money>{CURRENCY}[^\S\n]*[-+]?)|(?:(?<!\w)[-+])?(?<!\d)(?<!\d[.,/])(?<![^\W\d]-))(?P<whole>{WHOLE})(?P<part>\.\d+)?(?!\d)(?![.,]\d)(?!\s?%)", re.I)
_DAY_AND_MONTH = re.compile(r"(?:0?[1-9]|[12]\d|3[01])\.(?:0[1-9]|1[0-2])")


def _is_date(found: re.Match[str]) -> bool:
    """ "45.13.2026" is none: written with dots or hyphens, the day comes first and the month second."""
    day_first = re.fullmatch(r"(\d{1,2})[.-](\d{1,2})[.-]\d{4}", found.group())
    return not day_first or 1 <= int(day_first[1]) <= 31 and 1 <= int(day_first[2]) <= 12


def _amounts(text: str) -> list[str]:
    """The amounts in a text as they are written, each with its whole number. A figure counts as an amount when a currency stands before it, when
    its digits are grouped (12,34,567 or 1,234,567), or when it has two decimals; "31.03" alone is a day and a month."""
    from audit_agent.workpapers.documents import _SCALE
    text = _DATE.sub(lambda m: "\0" if _is_date(m) else m.group(), text)
    out = []
    for m in _AMOUNT.finditer(text):
        scale = re.match(rf"[^\S\n]?(?:{'|'.join(_SCALE)})\b", text[m.end():], re.I)
        bare = not m["money"] and not scale
        if bare and _DAY_AND_MONTH.fullmatch(m.group()):
            continue
        if m["money"] or len(m["part"] or ".00") == 3 and ("," in m["whole"] or m["part"]):
            out.append(" ".join((m.group() + (scale.group() if scale else "")).split()))
    return out


def extract_audit_fields_from_text(text: str) -> dict[str, Any]:
    """Extract common audit-relevant fields (invoice numbers, dates, amounts, tax IDs) from text."""
    invoice_nums = re.findall(r"\b(?:INV|INVOICE|PO|REF)[-#:\s]*([A-Z0-9-]{3,20})\b", text, flags=re.IGNORECASE)
    emails = re.findall(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", text)
    return {
        "invoice_or_ref_numbers": sorted(set(invoice_nums)),
        "dates": sorted({m.group() for m in _DATE.finditer(text) if _is_date(m)}),
        "monetary_amounts": _amounts(text),
        "emails": sorted(set(emails)),
    }


IMAGE_EXTENSIONS = formats.of("image") | {".gif"}   # a .gif can be read, but is not offered for upload


def _tesseract_tsv_to_lines(tsv: str) -> list[dict[str, Any]]:
    """Turn Tesseract TSV output into ordered visual lines with per-word confidence.

    Words are placed on a line by their vertical position, not by Tesseract's
    block numbers: it often reads each table column as a separate block, which
    would tear a table row apart. Lines run top-to-bottom, words left-to-right.
    """
    words: list[dict[str, Any]] = []
    for item in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        word = (item.get("text") or "").strip()
        if not word:
            continue
        x0, y0 = int(item.get("left") or 0), int(item.get("top") or 0)
        words.append({"text": word, "x0": x0, "x1": x0 + int(item.get("width") or 0),
                      "y0": y0, "y1": y0 + int(item.get("height") or 0),
                      "confidence": float(item.get("conf") or 0)})
    if not words:
        return []
    height = sorted(w["y1"] - w["y0"] for w in words)[len(words) // 2] or 1
    rows: list[list[dict[str, Any]]] = []
    centre = 0.0
    for word in sorted(words, key=lambda w: (w["y0"] + w["y1"], w["x0"])):
        middle = (word["y0"] + word["y1"]) / 2
        if rows and middle - centre <= 0.6 * height:
            rows[-1].append(word)
            centre += (middle - centre) / len(rows[-1])
        else:
            rows.append([word])
            centre = middle
    lines = []
    for number, row in enumerate(rows, 1):
        row.sort(key=lambda w: w["x0"])
        lines.append({"line": number, "top": min(w["y0"] for w in row), "words": row,
                      "text": " ".join(w["text"] for w in row)})
    return lines


def _cells(line: dict[str, Any]) -> list[str]:
    """Split an OCR line where the gap between words is far wider than a space."""
    words = line["words"]
    height = sorted(w["y1"] - w["y0"] for w in words)[len(words) // 2] or 1
    cells = [[words[0]["text"]]]
    for before, word in zip(words, words[1:]):
        if word["x0"] - before["x1"] > 1.8 * height:
            cells.append([])
        cells[-1].append(word["text"])
    return [" ".join(cell) for cell in cells]


def _ocr_tables(lines: list[dict[str, Any]], page: int) -> list[dict[str, Any]]:
    """Tables in an OCR page: a header line without figures, then lines with the same number of columns (3 or more)."""
    split = [_cells(line) for line in lines]
    tables: list[dict[str, Any]] = []
    i = 0
    while i < len(split):
        width = len(split[i])
        header = width >= 3 and not any(":" in c or re.search(r"\d{2}", c) for c in split[i])
        j = i + 1
        while header and j < len(split) and len(split[j]) == width:
            j += 1
        if header and j - i >= 2:
            tables.append({"page": page, "table_index": len(tables), "rows": split[i:j], "bbox": None})
            i = j
        else:
            i += 1
    return tables


def _weak_pages(result: dict[str, Any]) -> list[int]:
    """The pages without text or with hardly any."""
    if result.get("engine") == "pure_python_fallback":      # it knows one text for the whole file
        return list(range(1, int(result["total_pages"]) + 1)) if len(result["full_text"].strip()) < SHORT_PAGE else []
    return [int(p["page"]) for p in result["pages"] if len(p["text"].strip()) < SHORT_PAGE]


def _put_ocr_in(result: dict[str, Any], ocr: dict[str, Any] | None, weak: list[int]) -> None:
    """Merge what OCR read on the weak pages into the rest, and note which pages it gave and which nobody could read."""
    pages = {int(p["page"]): p for p in result["pages"]}
    looked = {int(p["page"]): p for p in (ocr or {}).get("pages", [])}
    for n in weak:
        page = pages.setdefault(n, {"page": n, "text": ""})
        seen = looked.get(n, {})
        if len(str(seen.get("text") or "").strip()) > len(page["text"].strip()):
            page.update(text=seen["text"], ocr_lines=seen.get("ocr_lines") or [])
            result["ocr_pages"].append(n)
        elif page.get("blank"):
            continue                                       # there is nothing on it to be read
        elif not page["text"].strip() and (page.get("pictures", 1) or n not in looked) or page.get("pictures", 1) and n not in looked:
            result["pages_not_read"].append(n)
    result["pages"] = [pages[n] for n in sorted(pages)]
    if result["ocr_pages"]:
        result["tables"] = sorted([*result.get("tables", []), *(t for t in (ocr or {}).get("tables", []) if t["page"] in result["ocr_pages"])], key=lambda t: int(t.get("page") or 0))
        result["full_text"] = "\n\n".join(p["text"] for p in result["pages"])


def _finalize_document(result: dict[str, Any], path: Path, extract_fields: bool) -> dict[str, Any]:
    """Attach extraction confidence, document classification and fields.

    Shared by read_pdf and read_image so a scanned invoice is scored and
    identified identically whether it arrived as a PDF or a photo.
    """
    if "extraction_confidence" not in result:
        result["extraction_confidence"] = _extraction_confidence(result)
    full_text = result.get("full_text", "")
    classification = classify_document(full_text)
    result["document_type"] = classification["document_type"]
    result["document_label"] = classification["label"]
    result["document_category"] = classification["category"]
    result["document_type_confidence"] = classification["confidence"]
    result["classification"] = classification
    extraction_score = result["extraction_confidence"]["score"]
    result["overall_confidence"] = round(
        extraction_score * (0.5 + 0.5 * classification["confidence"]), 3)
    result["file"] = str(path)
    if extract_fields:
        result["extracted_fields"] = extract_audit_fields_from_text(full_text)
    return result


def read_image(path: str, extract_fields: bool = True) -> dict[str, Any]:
    """OCR a scanned image (png/jpg/tiff/...) and identify what document it is.

    Needs Tesseract. Returns the same shape as read_pdf: full_text, pages,
    extraction_confidence, document_type and overall_confidence.
    """
    img_path = Path(path).expanduser().resolve()
    if not img_path.exists() or not img_path.is_file():
        return {"error": f"Image file not found: {path}"}

    tesseract = _which("tesseract")
    if not tesseract:
        return {"error": "Tesseract OCR is not installed; cannot read an image document.",
                "engine": "none", "full_text": "", "ocr_available": False}

    source = img_path
    tmpdir: tempfile.TemporaryDirectory | None = None
    try:
        # Tesseract reads PNG/JPEG/TIFF/BMP/GIF directly; normalise anything
        # else (e.g. webp) to PNG with Pillow when it is available.
        if img_path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif"}:
            try:
                from PIL import Image  # type: ignore[import-not-found]
                tmpdir = tempfile.TemporaryDirectory(prefix="genesisai_img_")
                source = Path(tmpdir.name) / "normalised.png"
                Image.open(str(img_path)).convert("RGB").save(str(source), "PNG")
            except Exception:
                source = img_path

        ocr = subprocess.run(
            [tesseract, str(source), "stdout", "-l", "eng", "--psm", "3",
             "-c", "preserve_interword_spaces=1", "tsv"],
            capture_output=True, text=True, check=False, timeout=120)
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()

    if ocr.returncode != 0:
        return {"error": f"OCR failed on the image ({ocr.returncode}).", "engine": "tesseract_ocr",
                "full_text": "", "ocr_available": True}

    lines = _tesseract_tsv_to_lines(ocr.stdout)
    result: dict[str, Any] = {
        "engine": "tesseract_ocr",
        "source_kind": "image",
        "total_pages": 1,
        "pages": [{"page": 1, "text": "\n".join(x["text"] for x in lines), "ocr_lines": lines}],
        "tables": _ocr_tables(lines, 1),
        "full_text": "\n".join(x["text"] for x in lines),
        "ocr_available": True,
        "ocr_pages": [1] if lines else [], "pages_not_read": [] if lines else [1],
    }
    return _finalize_document(result, img_path, extract_fields)


def read_document(path: str, **kwargs: Any) -> dict[str, Any]:
    """Read any supported document by extension: PDF -> read_pdf, image -> read_image."""
    ext = Path(path).suffix.lower()
    if ext in IMAGE_EXTENSIONS:
        return read_image(path, extract_fields=kwargs.get("extract_fields", True))
    return read_pdf(path, **kwargs)


def read_pdf(
    path: str,
    pages: list[int] | None = None,
    extract_tables: bool = True,
    extract_fields: bool = True,
) -> dict[str, Any]:
    """Read text, tables, and audit-relevant fields from a PDF file.

    Args:
        path: Path to the PDF file.
        pages: Optional 1-based list of page numbers to extract.
        extract_tables: Whether to attempt table extraction (when pdfplumber is installed).
        extract_fields: Whether to run regex-based audit field extraction on the text.

    Returns:
        Structured dictionary with extracted text, tables, engine used, and audit fields. ``ocr_pages`` are the pages whose
        text comes from OCR, ``pages_not_read`` those that hold something nobody could read.
    """
    pdf_path = Path(path).expanduser().resolve()
    if not pdf_path.exists() or not pdf_path.is_file():
        return {"error": f"PDF file not found: {path}"}

    result: dict[str, Any] | None = None
    for loader in (
        lambda: _extract_with_pdfplumber(pdf_path, pages, extract_tables),
        lambda: _extract_with_pypdf(pdf_path, pages),
        lambda: _extract_with_pdftotext(pdf_path),
    ):
        try:
            candidate = loader()
            if candidate is not None:
                result = candidate
                break
        except ImportError:
            continue
        except Exception:
            continue

    if result is None:
        result = _extract_pure_python(pdf_path)

    before = _extraction_confidence(result)
    ocr_capable = bool(_which("tesseract") and
                       (_which("pdftoppm") or _which("pdftocairo")))
    result.update(ocr_available=ocr_capable, ocr_pages=[], pages_not_read=[])

    # Pages without text, or with hardly any, are pictures more often than not: OCR looks at those pages and at no others.
    weak = _weak_pages(result)
    if weak:
        result["ocr_attempted"] = ocr_capable
        _put_ocr_in(result, _extract_with_ocr(pdf_path, weak) if ocr_capable else None, weak)
        if result["ocr_pages"] and not any(p["text"].strip() for p in result["pages"] if p["page"] not in result["ocr_pages"]):
            result["text_native_fallback"] = {"engine": result["engine"], "confidence": before["score"]}
            result["engine"] = "tesseract_ocr"             # a scan from the first page to the last
    result["extraction_confidence"] = _extraction_confidence(result)

    # Decide whether OCR would read the whole better. A text-native parse that came
    # back short or noisy has a bad text layer: run OCR and keep
    # whichever read is more confident, so the bot always reports its best.
    text_len = len((result.get("full_text") or "").strip())
    needs_ocr = text_len < 120 or result["extraction_confidence"]["score"] < 0.55

    if needs_ocr and ocr_capable and any(p["page"] not in weak and p["text"].strip() for p in result["pages"]):
        ocr_result = _extract_with_ocr(pdf_path, pages)
        if ocr_result is not None:
            ocr_result["extraction_confidence"] = _extraction_confidence(ocr_result)
            result["ocr_attempted"] = True
            # Keep the stronger read. OCR needs a small margin to displace a
            # text-native parse, since real text beats re-recognised text when
            # they are close.
            if ocr_result["extraction_confidence"]["score"] >= result["extraction_confidence"]["score"] + 0.05:
                ocr_result["text_native_fallback"] = {
                    "engine": result.get("engine"),
                    "confidence": result["extraction_confidence"]["score"],
                }
                ocr_result.update(ocr_available=True, ocr_attempted=True, pages_not_read=result["pages_not_read"],
                                  ocr_pages=[p["page"] for p in ocr_result["pages"] if p["text"].strip()])
                result = ocr_result
    elif (needs_ocr or result["pages_not_read"]) and not ocr_capable:
        result["ocr_recommended"] = True

    # --- document identification + confidence (shared with read_image) ----
    return _finalize_document(result, pdf_path, extract_fields)
