"""Data parsing tools for structured (CSV, TSV, JSON, Excel) and unstructured audit data."""

from __future__ import annotations

import csv
import json
import re
from pathlib import Path
from typing import Any

from audit_agent.tools import office_file
from audit_agent.tools.pdf_reader import CURRENCY, DATE, WHOLE, pages_note, read_pdf


def _parse_ocr_transaction_lines(pages: list[dict[str, Any]], max_rows: int | None = None) -> list[dict[str, Any]]:
    """Map OCR word boxes to transaction columns using the PDF's header positions."""
    active: list[dict[str, Any]] | None = None
    found: list[dict[str, Any]] = []
    date_re = re.compile(r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b")
    amount_terms = ("amount", "debit", "credit", "withdraw", "deposit")
    for page in pages:
        page_num = int(page.get("page", 1))
        for line in page.get("ocr_lines", []):
            words = sorted(line.get("words", []), key=lambda w:w["x0"])
            if not words: continue
            # Adjacent words belong to one header cell when their visual gap is small.
            groups: list[dict[str, Any]] = []
            for word in words:
                if groups and word["x0"] - groups[-1]["x1"] <= 100:
                    groups[-1]["words"].append(word)
                    groups[-1]["x1"] = word["x1"]
                else:
                    groups.append({"words":[word],"x0":word["x0"],"x1":word["x1"]})
            for group in groups:
                group["text"] = " ".join(w["text"] for w in group["words"])
                group["center"] = (group["x0"] + group["x1"]) / 2
            labels = [g["text"] for g in groups]
            norm_labels = [re.sub(r"[^a-z0-9]+", "_", x.lower()).strip("_") for x in labels]
            date_cols = [i for i,h in enumerate(norm_labels) if "date" in h or h in {"value_dt","txn_dt"}]
            money_cols = [i for i,h in enumerate(norm_labels) if any(k in h for k in amount_terms)]
            if date_cols and money_cols:
                active = groups
                continue
            if not active:
                continue
            active_labels = [g["text"] for g in active]
            active_norms = [re.sub(r"[^a-z0-9]+", "_", x.lower()).strip("_") for x in active_labels]
            date_idx = next((i for i,h in enumerate(active_norms) if "date" in h or h in {"value_dt","txn_dt"}), None)
            money_indices = [i for i,h in enumerate(active_norms) if any(k in h for k in amount_terms)]
            if date_idx is None or not money_indices: continue
            centers = [g["center"] for g in active]
            values: list[list[str]] = [[] for _ in active]
            row_confs=[]
            for word in words:
                center=(word["x0"]+word["x1"])/2
                col_idx=min(range(len(centers)),key=lambda i:abs(centers[i]-center))
                values[col_idx].append(word["text"])
                if word.get("confidence",-1) >= 0: row_confs.append(word["confidence"])
            cells=[" ".join(v) for v in values]
            if not date_re.search(cells[date_idx]): continue
            from audit_agent.tools.cleaner import parse_currency_or_number
            if not any(parse_currency_or_number(cells[i]) is not None for i in money_indices): continue
            record={active_labels[i]:cells[i] for i in range(len(active_labels))}
            record.update({"source_page":page_num,"source_table":0,"source_row":line.get("line"),
                           "extraction_confidence":round(sum(row_confs)/len(row_confs),1) if row_confs else None,
                           "mapping_status":"OCR_REVIEW_REQUIRED"})
            found.append(record)
            if max_rows is not None and len(found)>=max_rows: return found
    return found


class _XlsbSheetView:
    """A worksheet facade over pyxlsb rows exposing the bits parser.py uses."""

    def __init__(self, title: str, rows: list[tuple], sheet_state: str = "visible") -> None:
        self.title = title
        self.sheet_state = sheet_state
        self._rows = rows

    def iter_rows(self, values_only: bool = True):
        return iter(self._rows)


class _XlsbWorkbookView:
    def __init__(self, sheets: list["_XlsbSheetView"]) -> None:
        self.worksheets = sheets
        self.sheetnames = [s.title for s in sheets]

    def __getitem__(self, name: str) -> "_XlsbSheetView":
        for sheet in self.worksheets:
            if sheet.title == name:
                return sheet
        raise KeyError(name)

    def close(self) -> None:  # parity with openpyxl read-only workbooks
        return None


class _LegacyXlsSheetView:
    """A worksheet facade over optional xlrd rows for the shared table parser."""

    def __init__(self, title: str, rows: list[tuple[Any, ...]]) -> None:
        self.title = title
        self._rows = rows

    def iter_rows(self, values_only: bool = True):
        return iter(self._rows)


class _LegacyXlsWorkbookView:
    def __init__(self, sheets: list[_LegacyXlsSheetView]) -> None:
        self.worksheets = sheets
        self.sheetnames = [sheet.title for sheet in sheets]

    def __getitem__(self, name: str) -> _LegacyXlsSheetView:
        for sheet in self.worksheets:
            if sheet.title == name:
                return sheet
        raise KeyError(name)

    def close(self) -> None:
        return None


def _load_xls_workbook(path: str):
    """Load an Excel 97-2003 workbook through xlrd when that optional parser exists."""
    try:
        import xlrd  # type: ignore[import-not-found]
    except ImportError:
        return {"error": "xlrd is required to parse legacy .xls files", "records": [], "row_count": 0}
    workbook = xlrd.open_workbook(path, on_demand=True)
    sheets = []
    for sheet in workbook.sheets():
        rows = []
        for row_idx in range(sheet.nrows):
            values = []
            for col_idx in range(sheet.ncols):
                cell = sheet.cell(row_idx, col_idx)
                value = cell.value
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        value = xlrd.xldate.xldate_as_datetime(value, workbook.datemode)
                    except (ValueError, OverflowError):
                        pass
                elif cell.ctype in {xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK}:
                    value = None
                values.append(value)
            rows.append(tuple(values))
        sheets.append(_LegacyXlsSheetView(sheet.name, rows))
    workbook.release_resources()
    return _LegacyXlsWorkbookView(sheets)


_XLSB_ERRORS = {"0x0": "#NULL!", "0x7": "#DIV/0!", "0xf": "#VALUE!", "0x17": "#REF!", "0x1d": "#NAME?", "0x24": "#NUM!", "0x2a": "#N/A"}


def _xlsb_records(path: str, part: str) -> list[tuple[int, bytes]]:
    """The records of one part of a binary workbook: each a number that says what it is, a length and that many bytes."""
    import zipfile
    with zipfile.ZipFile(path) as package:
        if part not in package.namelist():
            return []
        raw = package.read(part)

    def varying(at: int, most: int) -> tuple[int, int]:
        value = 0
        for n in range(most):
            byte = raw[at]
            at += 1
            value |= (byte & 0x7F) << 7 * n
            if not byte & 0x80:
                break
        return value, at

    found, at = [], 0
    while at < len(raw):
        try:
            record, at = varying(at, 2)
            size, at = varying(at, 4)
        except IndexError:
            break
        found.append((record, raw[at:at + size]))
        at += size
    return found


def _xlsb_date_styles(path: str) -> set[int]:
    """The cell styles of a binary workbook that show a number as a date. A date is stored as a day number there, and only its
    style tells it from an amount."""
    import re
    import struct
    codes: dict[int, str] = {}
    styles: set[int] = set()
    seen, inside = 0, False
    for record, body in _xlsb_records(path, "xl/styles.bin"):
        if record == 44 and len(body) >= 6:                       # a number format of the file's own
            number, length = struct.unpack_from("<HI", body)
            codes[number] = body[6:6 + 2 * length].decode("utf-16-le", errors="replace")
        elif record in (617, 618):                                # the list of cell styles begins, ends
            inside = record == 617
        elif record == 47 and inside and len(body) >= 4:
            number = struct.unpack_from("<H", body, 2)[0]
            plain = re.sub(r'"[^"]*"|\\.|\[[^\]]*\]', "", codes.get(number, "")).casefold()
            if number in (14, 15, 16, 17, 22) or 27 <= number <= 36 or 50 <= number <= 58 or re.search(r"[dy]|mmm", plain):
                styles.add(seen)
            seen += 1
    return styles


def _xlsb_hidden(path: str) -> set[int]:
    """Which sheets of a binary workbook (counted from 0) are hidden."""
    sheets = [body for record, body in _xlsb_records(path, "xl/workbook.bin") if record == 156]
    return {n for n, body in enumerate(sheets) if any(body[:4])}


def _xlsb_rows(sheet: Any, dates: set[int]) -> list[tuple[Any, ...]]:
    """Every row of a binary worksheet, with dates as dates and errors in the words Excel shows. The reader's own loop drops the
    style of a cell, without which a date is only a number, so its records are gone through here."""
    import datetime as dt
    from pyxlsb import biff12  # type: ignore[import-not-found]

    def value(item: Any, kind: int) -> Any:
        v = item.v
        if kind == biff12.STRING:
            return sheet._stringtable[v] if sheet._stringtable is not None else None
        if kind in (biff12.BOOLERR, biff12.FORMULA_BOOLERR):
            return _XLSB_ERRORS.get(v, v)
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            if item.style & 0xFFFFFF in dates and 0 < v < 2958466:
                return (dt.datetime(1899, 12, 30) + dt.timedelta(days=float(v))).replace(microsecond=0)
            return int(v) if float(v).is_integer() and abs(v) < 1e15 else v
        return v

    rows: list[dict[int, Any]] = []
    sheet._reader.seek(sheet._data_offset)
    for kind, item in sheet._reader:
        if kind == biff12.ROW:
            while len(rows) <= item.r:
                rows.append({})
        elif biff12.BLANK <= kind <= biff12.FORMULA_BOOLERR and rows:
            if (v := value(item, kind)) not in (None, ""):
                rows[-1][item.c] = v
        elif kind == biff12.SHEETDATA_END:
            break
    width = max((c + 1 for row in rows for c in row), default=0)
    while rows and not rows[-1]:
        rows.pop()
    return [tuple(row.get(c) for c in range(width)) for row in rows]


def _load_xlsb_workbook(path: str):
    """Load an .xlsb workbook into the openpyxl-compatible view, or an error dict."""
    try:
        from pyxlsb import open_workbook  # type: ignore[import-not-found]
    except ImportError:
        return {"error": "pyxlsb is required to parse .xlsb files", "records": [], "row_count": 0}
    sheets: list[_XlsbSheetView] = []
    dates, hidden = _xlsb_date_styles(path), _xlsb_hidden(path)
    with open_workbook(path) as wb:
        for n, name in enumerate(wb.sheets):
            with wb.get_sheet(n + 1) as sheet:
                sheets.append(_XlsbSheetView(name, _xlsb_rows(sheet, dates), "hidden" if n in hidden else "visible"))
    return _XlsbWorkbookView(sheets)


def _heading_row(rows: list[tuple[Any, ...]]) -> int | None:
    """The row of a sheet that names its columns: different words side by side, with figures or dates in the rows under it."""
    for at, row in enumerate(rows[:50]):
        cells = [v for v in row if v not in (None, "")]
        words = [str(v).strip().casefold() for v in cells if isinstance(v, str) and re.search(r"[^\W\d_]", v)]
        years = [v for v in cells if hasattr(v, "year") or re.fullmatch(r"(?:\d{1,2}[-./]\d{1,2}[-./])?(?:19|20)\d\d(?:\s*[-/]\s*\d\d(?:\d\d)?)?", str(v).strip())]      # "31-03-2026", 2025, "2025-26"
        if len(cells) < 3 or not words or len(words) + len(years) < len(cells) or len(set(words)) < len(words) or len(set(map(str, years))) < len(years):
            continue
        under = [r for r in rows[at + 1:at + 6] if any(v not in (None, "") for v in r)]
        if under and all(sum(v not in (None, "") for v in r) >= 2 for r in under[:1]) and any(not isinstance(v, (str, bool, type(None))) for r in under for v in r):
            return at
    return None


def _headings_misread(columns: list[str], records: list[dict[str, Any]]) -> bool:
    """Whether the row taken for the headings cannot be them: no rows under it, unnamed columns that hold data, a row of
    values, or a second line of headings under it."""
    if not records or not columns:
        return True
    if any(None in r for r in records[:200]):
        return True  # rows wider than the heading line: a title was taken for the headings
    names = [str(c or "").strip() for c in columns]
    if any(re.fullmatch(r"\d{1,4}[-/.]\d{1,2}[-/.]\d{1,4}|-?[\d,]+\.\d+", n) for n in names):
        return True
    unnamed = [c for c, n in zip(columns, names) if not n or re.fullmatch(r"blank_\d+|unnamed.*", n, re.I)]
    if any(sum(r.get(c) not in (None, "") for r in records) >= 0.3 * len(records) for c in unnamed):
        return True
    first = [v for k, v in records[0].items() if not str(k).startswith("__") and v not in (None, "")]
    return len(first) >= 3 and all(isinstance(v, str) and not re.search(r"\d", v) and len(v) <= 40 for v in first) \
        and len(records) > 2 and any(re.search(r"\d", str(v)) for v in records[1].values() if v is not None)


def parse_tabular_file(
    path: str,
    sheet_name: str | None = None,
    delimiter: str | None = None,
    max_rows: int | None = None,
) -> dict[str, Any]:
    """Parse CSV, TSV, JSON, JSONL, Excel (.xlsx), or table-based PDF files.

    Args:
        path: File path to parse.
        sheet_name: Optional Excel sheet name (defaults to active sheet).
        delimiter: Optional delimiter override for delimited text files.
        max_rows: Optional limit on number of rows returned.

    Returns:
        Dictionary containing columns, row_count, and parsed records.
    """
    file_path = Path(path).expanduser().resolve()
    if not file_path.exists() or not file_path.is_file():
        return {"error": f"File not found: {path}", "records": [], "row_count": 0}

    ext = file_path.suffix.lower()
    records: list[dict[str, Any]] = []
    columns: list[str] = []

    if ext in {".csv", ".tsv"}:
        sep = delimiter or ("\t" if ext == ".tsv" else ",")
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle, delimiter=sep)
            columns = list(reader.fieldnames or [])
            for idx, row in enumerate(reader):
                if max_rows is not None and idx >= max_rows:
                    break
                records.append(dict(row))

    elif ext == ".json":
        raw = json.loads(file_path.read_text(encoding="utf-8"))
        if isinstance(raw, list):
            records = [r if isinstance(r, dict) else {"value": r} for r in raw]
        elif isinstance(raw, dict):
            # Support wrapped payloads like {"records": [...]} or {"transactions": [...]}
            list_values = [v for v in raw.values() if isinstance(v, list)]
            if list_values and all(isinstance(item, dict) for item in list_values[0]):
                records = list_values[0]
            else:
                records = [raw]
        if max_rows is not None:
            records = records[:max_rows]
        if records:
            columns = list(records[0].keys())

    elif ext == ".jsonl":
        with file_path.open("r", encoding="utf-8") as handle:
            for idx, line in enumerate(handle):
                if max_rows is not None and idx >= max_rows:
                    break
                stripped = line.strip()
                if stripped:
                    obj = json.loads(stripped)
                    records.append(obj if isinstance(obj, dict) else {"value": obj})
        if records:
            columns = list(records[0].keys())

    elif ext == ".txt":
        return {"error": "Plain-text evidence is readable as a document, not as a tabular dataset.",
                "records": [], "row_count": 0}

    elif ext in {".xlsx", ".xlsm", ".xlsb", ".xls"}:
        if ext == ".xlsb":
            wb = _load_xlsb_workbook(str(file_path))
            if isinstance(wb, dict):          # loader returned an error payload
                return wb
        elif ext == ".xls":
            wb = _load_xls_workbook(str(file_path))
            if isinstance(wb, dict):
                return wb
        else:
            try:
                import openpyxl  # type: ignore[import-not-found]
            except ImportError:
                return {"error": "openpyxl is required to parse .xlsx files", "records": [], "row_count": 0}
            wb = openpyxl.load_workbook(office_file.readable(file_path), data_only=True, read_only=True)

        def header_score(row: tuple[Any, ...]) -> int:
            cells = [re.sub(r"[^a-z0-9]+", " ", str(v or "").lower()).strip() for v in row]
            text = " ".join(cells)
            score = 0
            score += 4 if any(re.search(r"\b(date|posting date|value date|transaction date)\b", c) for c in cells) else 0
            score += 4 if any(re.search(r"\b(amount|bank amount|debit|credit|deposit|withdrawal|paid|received)\b", c) for c in cells) else 0
            score += 2 if any(re.search(r"\b(reference|ref|utr|voucher|cheque|description|narration|particulars)\b", c) for c in cells) else 0
            score += min(4, sum(bool(c) for c in cells))
            # A header needs transaction signals; title rows are not sufficient.
            if not (re.search(r"\b(date|posting date|value date|transaction date)\b", text)
                    and re.search(r"\b(amount|bank amount|debit|credit|deposit|withdrawal|paid|received)\b", text)):
                return 0
            return score

        candidates: list[tuple[int, int, Any, list[tuple[Any, ...]]]] = []
        sheets = [wb[sheet_name]] if sheet_name and sheet_name in wb.sheetnames else list(wb.worksheets)
        for ws_candidate in sheets:
            raw = list(ws_candidate.iter_rows(values_only=True))
            header_idx = -1
            score = 0
            for idx, row in enumerate(raw[:50]):
                current = header_score(row)
                if current > score:
                    header_idx, score = idx, current
            if header_idx >= 0:
                # Prefer a real transaction table over side summaries when headers are similar.
                populated = sum(1 for row in raw[header_idx + 1:] if any(v not in (None, "") for v in row))
                candidates.append((score, populated, ws_candidate, raw))
        plain_heading: int | None = None
        if not candidates:                               # no dates with amounts: a list of accounts, assets or balances is a table too
            for ws_candidate in sheets:
                if getattr(ws_candidate, "sheet_state", "visible") != "visible":
                    continue
                raw = list(ws_candidate.iter_rows(values_only=True))
                at = _heading_row(raw)
                if at is not None:
                    candidates.append((0, len(raw) - at, ws_candidate, raw))
        if candidates:
            best, _, ws, raw = max(candidates, key=lambda x: (x[0], x[1]))
            plain_heading = _heading_row(raw) if not best else None
            header_idx = plain_heading if plain_heading is not None else max((idx for idx, row in enumerate(raw[:50]) if header_score(row)),
                                                                             key=lambda idx: header_score(raw[idx]))
            raw_headers = [str(v).strip() if v is not None else "" for v in raw[header_idx]]
            columns = []
            used: dict[str, int] = {}
            for idx, label in enumerate(raw_headers):
                base = label or f"blank_{idx + 1}"
                count = used.get(base.casefold(), 0) + 1
                used[base.casefold()] = count
                columns.append(base if count == 1 else f"{base}_{count}")
            for source_row, row in enumerate(raw[header_idx + 1:], start=header_idx + 2):
                if max_rows is not None and len(records) >= max_rows:
                    break
                values = list(row) + [None] * max(0, len(columns) - len(row))
                if not any(v not in (None, "") for v in values):
                    continue
                record = {columns[i]: values[i] for i in range(len(columns))}
                record["__source_row__"] = source_row
                records.append(record)
            selected_sheet = ws.title
            selected_header_row = header_idx + 1
        else:
            selected_sheet = None
            selected_header_row = None
        wb.close()
    elif ext == ".pdf":
        pdf = read_pdf(str(file_path), extract_tables=True)
        if "error" in pdf:
            return {"error": pdf["error"], "records": [], "row_count": 0}
        unseen = {"not_read": pages_note(pdf)} if pdf.get("pages_not_read") else {}
        tables = pdf.get("tables", [])
        selected: list[tuple[list[str], list[list[Any]], int, int]] = []
        for table in tables:
            raw_rows = table.get("rows") or []
            for header_index, row in enumerate(raw_rows[:10]):
                headers = [str(v or "").strip() for v in row]
                normalized = [re.sub(r"[^a-z0-9]+", "_", h.lower()).strip("_") for h in headers]
                has_date = any("date" in h or h in {"value_dt", "txn_dt"} for h in normalized)
                has_money = any(any(k in h for k in ("amount", "debit", "credit", "withdraw", "deposit"))
                                for h in normalized)
                if has_date and has_money and any(headers):
                    selected.append((headers, raw_rows[header_index + 1:],
                                     int(table.get("page", 1)), int(table.get("table_index", 0))))
                    break
        if not selected:
            # Dependency-free fallback for text PDFs and OCR text laid out in
            # aligned columns. Keep only rows with a recognizable date and
            # transaction amount; uncertain narrative-only lines are omitted.
            from audit_agent.tools.cleaner import parse_currency_or_number
            page_texts = pdf.get("pages") or [{"page": 1, "text": pdf.get("full_text", "")}]
            if pdf.get("engine") == "tesseract_ocr":
                ocr_records = _parse_ocr_transaction_lines(page_texts, max_rows=max_rows)
                if ocr_records:
                    columns = list(ocr_records[0].keys())
                    return {"file":str(file_path), "format":"pdf", "engine":pdf.get("engine"),
                            "columns":columns, "row_count":len(ocr_records), "records":ocr_records, **unseen}
            active_headers: list[str] | None = None
            active_starts: list[int] = []
            page_records: list[dict[str, Any]] = []
            for page_obj in page_texts:
                page_num = int(page_obj.get("page", 1))
                for line_no, line in enumerate(str(page_obj.get("text", "")).splitlines(), start=1):
                    header_line = line.rstrip("\r\n")
                    parts = [p.strip() for p in re.split(r"\s{2,}|\t+", header_line.strip()) if p.strip()]
                    if len(parts) < 2:
                        continue
                    norm_parts = [re.sub(r"[^a-z0-9]+", "_", p.lower()).strip("_") for p in parts]
                    header_date = any("date" in h or h in {"value_dt", "txn_dt"} for h in norm_parts)
                    header_amount = any(any(k in h for k in ("amount", "debit", "credit", "withdraw", "deposit"))
                                        for h in norm_parts)
                    if header_date and header_amount:
                        active_headers = parts
                        active_starts = []
                        cursor = 0
                        for part in parts:
                            start = header_line.find(part, cursor)
                            if start < 0:
                                active_starts = []
                                break
                            active_starts.append(start)
                            cursor = start + len(part)
                        continue
                    if not active_headers:
                        continue
                    normalized_headers = [re.sub(r"[^a-z0-9]+", "_", h.lower()).strip("_") for h in active_headers]
                    date_idx = next((i for i,h in enumerate(normalized_headers) if "date" in h or h in {"value_dt","txn_dt"}), None)
                    amount_indices = [i for i,h in enumerate(normalized_headers)
                                      if any(k in h for k in ("amount","debit","credit","withdraw","deposit"))]
                    narration_idx = next((i for i,h in enumerate(normalized_headers)
                                          if any(k in h for k in ("narration","description","particular","memo","details","remarks"))), None)
                    # Use the header's character columns to preserve blank
                    # debit/credit cells; splitting on whitespace would shift
                    # a credit-only amount into the debit column.
                    if active_starts and len(header_line) > active_starts[0]:
                        values = [header_line[start:active_starts[i+1] if i+1 < len(active_starts) else None].strip()
                                  for i, start in enumerate(active_starts)]
                    else:
                        values = list(parts)
                    if len(values) > len(active_headers) and narration_idx is not None:
                        excess = len(values) - len(active_headers)
                        end = min(len(values), narration_idx + excess + 1)
                        values[narration_idx:end] = [" ".join(values[narration_idx:end])]
                    values = values[:len(active_headers)] + [""] * max(0, len(active_headers)-len(values))
                    row = {active_headers[i]: values[i] for i in range(len(active_headers))}
                    date_val = values[date_idx] if date_idx is not None else ""
                    has_date_value = bool(re.search(r"\b(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b", str(date_val)))
                    has_amount_value = any(parse_currency_or_number(values[i]) is not None for i in amount_indices)
                    if has_date_value and has_amount_value:
                        row.update({"source_page":page_num, "source_table":0, "source_row":line_no})
                        page_records.append(row)
            if page_records:
                records = page_records[:max_rows] if max_rows is not None else page_records
                columns = list(records[0].keys())
                return {"file":str(file_path), "format":"pdf", "engine":pdf.get("engine"),
                        "columns":columns, "row_count":len(records), "records":records, **unseen}
            return {"error": "No transaction rows could be safely read from the PDF. Check that its columns are extractable or install local OCR for scanned files.",
                    "records": [], "row_count": 0, "format": "pdf", "engine": pdf.get("engine"),
                    "full_text": pdf.get("full_text", "")[:4000], "ocr_available": pdf.get("ocr_available", False)}
        columns = []
        for headers, _, _, _ in selected:
            for i, header in enumerate(headers):
                col = header or f"column_{i+1}"
                if col not in columns: columns.append(col)
        for headers, data_rows, page_num, table_num in selected:
            local_columns = [h or f"column_{i+1}" for i, h in enumerate(headers)]
            for row_index, row in enumerate(data_rows):
                if max_rows is not None and len(records) >= max_rows:
                    break
                values = list(row) + [None] * max(0, len(local_columns) - len(row))
                record = {local_columns[i]: values[i] for i in range(len(local_columns))}
                if any(v not in (None, "") for v in record.values()):
                    record["source_page"] = page_num
                    record["source_table"] = table_num
                    record["source_row"] = row_index + 1
                    records.append(record)
    else:
        return {"error": f"Unsupported tabular format: {ext}", "records": [], "row_count": 0}

    if ext in {".csv", ".tsv", ".xlsx", ".xlsm"} and max_rows is None and (not delimiter or ext == ".csv") and _headings_misread(columns, records):
        # The headings are not on the first line, are written over two lines, or name no date: read it as any client's sheet is read.
        from audit_agent.tools.bank_books import read_any_layout
        try:
            other = read_any_layout(file_path, sheet_name)
        except Exception:
            other = None
        if other:
            columns, records = other["columns"], other["records"]
            selected_sheet, selected_header_row = other["sheet_name"], other["header_row"]

    return {
        "file": str(file_path),
        "format": ext.lstrip("."),
        "columns": columns,
        "row_count": len(records),
        "records": records,
        **({"sheet_name": selected_sheet, "header_row": selected_header_row} if ext in {".xlsx", ".xlsm", ".xlsb"} else {}),
        **(unseen if ext == ".pdf" else {}),
    }


def parse_unstructured_text(text: str, pattern_type: str = "key_value") -> dict[str, Any]:
    """Parse unstructured text (e.g., PDF output or logs) into structured records.

    Args:
        text: Raw text content.
        pattern_type: One of 'key_value', 'line_items', or 'log_entries'.

    Returns:
        Structured dictionary of extracted items.
    """
    if pattern_type == "key_value":
        pairs: dict[str, str] = {}
        for line in text.splitlines():
            match = re.match(r"^\s*([A-Za-z][A-Za-z0-9 _/-]{1,40})\s*[:=]\s*(.+?)\s*$", line)
            if match:
                key = re.sub(r"[^a-z0-9]+", "_", match.group(1).strip().lower()).strip("_")
                pairs[key] = match.group(2).strip()
        return {"pattern_type": pattern_type, "extracted": pairs, "count": len(pairs)}

    if pattern_type == "line_items":
        items: list[dict[str, Any]] = []
        # Matches lines like: "2026-10-01 | INV-1001 | Acme Corp | $1,250.00" or whitespace-separated
        pattern = re.compile(
            rf"(?P<date>{DATE})?\s*[|\t ]+\s*"
            r"(?P<description>[A-Za-z0-9 .,&'/-]{3,}?)\s+[|\t ]+\s*"
            rf"(?P<amount>[-+(]?(?:{CURRENCY}\s*)?{WHOLE}\.\d{{2}}\)?)\s*$", re.I
        )
        for line in text.splitlines():
            m = pattern.search(line.strip())
            if m:
                items.append({k: v for k, v in m.groupdict().items() if v is not None})
        return {"pattern_type": pattern_type, "items": items, "count": len(items)}

    if pattern_type == "log_entries":
        entries: list[dict[str, str]] = []
        log_re = re.compile(
            r"^(?P<timestamp>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)\s+"
            r"(?P<level>INFO|WARN|WARNING|ERROR|CRITICAL|AUDIT)\s+(?P<message>.+)$"
        )
        for line in text.splitlines():
            m = log_re.match(line.strip())
            if m:
                entries.append(m.groupdict())
        return {"pattern_type": pattern_type, "entries": entries, "count": len(entries)}

    return {"error": f"Unknown pattern_type: {pattern_type}"}
