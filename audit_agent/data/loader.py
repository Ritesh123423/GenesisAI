"""Stream tabular sources into row sequences without loading whole files into memory.

Reuses the Phase A format detection and the legacy-Excel reader. Nothing is
dropped silently: skipped blank rows, rows beyond the load limit, cells beyond
the header width and repeated header rows are all counted and reported.
"""

from __future__ import annotations

import csv
import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterator

from audit_agent.data.values import classify, shape
from audit_agent.tools.format_detection import detect_format
from audit_agent.workpapers.readers import second_heading_row

LOADER_VERSION = "1"
MAX_ROWS_PER_TABLE = 500_000
MAX_COLUMNS = 300
MAX_JSON_BYTES = 100 * 1024 * 1024
COUNT_REMAINDER_UP_TO = 5_000_000
HEADER_SCAN_ROWS = 40
EXCEL = {".xlsx", ".xlsm"}
LEGACY_EXCEL = {".xls", ".xlsb"}      # read by the parser into the same view
TEXT_TABLES = {".csv", ".tsv", ".txt"}
JSON_TABLES = {".json", ".jsonl"}
SUPPORTED = EXCEL | LEGACY_EXCEL | TEXT_TABLES | JSON_TABLES
NOT_SUPPORTED = {
    ".pdf": "PDF documents are not datasets. Use document questions, or convert the table to a spreadsheet.",
    ".docx": "Word documents are not datasets.", ".pptx": "PowerPoint files are not datasets.",
}


class LoadError(Exception):
    """A source that cannot be read as a table, with a message fit to show a user."""


@dataclass
class TableSource:
    name: str
    headers: list[str]
    original_headers: list[str]
    header_rows: list[int]
    header_confidence: float
    rows: Callable[[], Iterator[tuple[int, list[Any]]]]
    warnings: list[dict[str, Any]] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


def _warn(code: str, message: str, **extra: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **extra}


def _blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _row_blank(row: list[Any] | tuple[Any, ...]) -> bool:
    return all(_blank(value) for value in row)


def detect_header(buffer: list[tuple[int, list[Any]]]) -> tuple[int | None, list[int], float, list[str]]:
    """Find the header row without assuming it is first. Returns ``(index, header_rows, confidence, notes)``."""
    notes: list[str] = []
    width = max((len(row) - next((i for i, v in enumerate(reversed(row)) if not _blank(v)), len(row))
                 for _, row in buffer), default=0)
    if not width:
        return None, [], 0.0, ["The sheet has no values."]
    candidates = []
    for position, (_, row) in enumerate(buffer[:HEADER_SCAN_ROWS]):
        cells = [value for value in row[:width] if not _blank(value)]
        if len(cells) < max(1, int(width * 0.6)):
            continue
        textual = [v for v in cells if isinstance(v, str) and classify(v)[0] in {"text", "date_ambiguous"}]
        unique = len({str(v).strip().casefold() for v in cells})
        below = buffer[position + 1: position + 6]
        if not below:
            continue
        contrast = 0
        for column in range(width):
            head = row[column] if column < len(row) else None
            sample = [r[column] for _, r in below if column < len(r) and not _blank(r[column])]
            if sample and not _blank(head) and classify(head)[0] == "text" and \
                    any(classify(v)[0] in {"int", "decimal", "date"} for v in sample):
                contrast += 1
        score = 0.35 * (len(textual) / len(cells)) + 0.25 * (unique / len(cells)) + \
            0.25 * min(1.0, len(cells) / width) + 0.15 * min(1.0, contrast / max(1, width // 3))
        candidates.append((score, position, len(textual) / len(cells), unique / len(cells)))
    good = [c for c in candidates if c[2] >= 0.8 and c[3] >= 0.8]
    if not good:
        return None, [], 0.3, notes + ["No row looks like a header, so columns were named column_1, column_2 and so on."]
    score, position, _, _ = max(good[:3], key=lambda c: c[0] - 0.02 * c[1])
    header_rows = [position]
    row = buffer[position][1]
    below = buffer[position + 1][1] if position + 1 < len(buffer) else []
    blanks = sum(_blank(v) for v in row[:width])
    # A group header row above a sub-header row: combine the two, and say so.
    if blanks >= max(2, int(width * 0.25)) and below and \
            all(classify(v)[0] == "text" for v in below[:width] if not _blank(v)) and \
            sum(not _blank(v) for v in below[:width]) >= int(width * 0.6) or \
            second_heading_row([[None if _blank(v) else v for v in r] for _, r in buffer], position):
        header_rows.append(position + 1)
        notes.append("Two header rows were combined into one name per column.")
    confidence = round(min(0.98, 0.4 + score * 0.6), 2)
    if position > 0:
        notes.append(f"{position} row(s) before the header were treated as titles or notes.")
    return position, header_rows, confidence, notes


def _headers(buffer: list[tuple[int, list[Any]]], position: int | None, header_rows: list[int],
             width: int) -> tuple[list[str], list[str], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    if position is None:
        return [f"column_{i + 1}" for i in range(width)], [], warnings
    originals = []
    for column in range(width):
        parts = []
        for index in header_rows:
            row = buffer[index][1]
            value = row[column] if column < len(row) else None
            if not _blank(value):
                parts.append(" ".join(str(value).split()))
        originals.append(" ".join(parts))
    names: list[str] = []
    seen: dict[str, int] = {}
    duplicated: list[str] = []
    missing: list[int] = []
    for column, label in enumerate(originals):
        if not label:
            label = f"column_{column + 1}"
            missing.append(column + 1)
        key = label.casefold()
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > 1:
            duplicated.append(label)
            label = f"{label}_{seen[key]}"
        names.append(label)
    if duplicated:
        warnings.append(_warn("duplicate_headers", "Some column names repeat; later copies were numbered.",
                              columns=sorted(set(duplicated))))
    if missing:
        warnings.append(_warn("missing_headers", "Some columns had no header and were named by position.",
                              column_numbers=missing))
    return names, originals, warnings


def _build(name: str, source_rows: Iterator[tuple[int, list[Any]]], limits: dict[str, int]) -> TableSource:
    """Detect the header from a buffer, then stream the rest while counting what is skipped."""
    buffer = list(itertools.islice(source_rows, 300))
    position, header_rows, confidence, notes = detect_header(buffer)
    width = max((len(row) - next((i for i, v in enumerate(reversed(row)) if not _blank(v)), len(row))
                 for _, row in buffer), default=0)
    warnings = [_warn("header_note", note) for note in notes]
    if width > limits["columns"]:
        warnings.append(_warn("columns_limit", f"Only the first {limits['columns']} of {width} columns were read.",
                              columns_total=width))
        width = limits["columns"]
    headers, originals, extra = _headers(buffer, position, header_rows, width)
    warnings += extra
    start = (max(header_rows) + 1) if position is not None else 0
    header_signature = [str(v).strip().casefold() for v in
                        (buffer[position][1][:width] if position is not None else [])]
    stats: dict[str, Any] = {"empty_rows_skipped": 0, "rows_not_loaded": 0, "rows_not_loaded_exact": True,
                             "cells_beyond_header": 0, "repeated_header_rows": [], "truncated": False}

    def rows() -> Iterator[tuple[int, list[Any]]]:
        loaded = 0
        stats.update(empty_rows_skipped=0, rows_not_loaded=0, cells_beyond_header=0, repeated_header_rows=[],
                     truncated=False, rows_not_loaded_exact=True)
        # The source is a stream: rows() can be consumed once per table.
        for number, row in itertools.chain(buffer[start:], source_rows):
            values = list(row[:width]) + [None] * max(0, width - len(row))
            if _row_blank(row):
                stats["empty_rows_skipped"] += 1
                continue
            if any(not _blank(v) for v in row[width:]):
                stats["cells_beyond_header"] += 1
            if loaded >= limits["rows"]:
                stats["truncated"] = True
                stats["rows_not_loaded"] += 1
                if stats["rows_not_loaded"] >= COUNT_REMAINDER_UP_TO:
                    stats["rows_not_loaded_exact"] = False
                    break
                continue
            if header_signature and len(stats["repeated_header_rows"]) < 1000 and \
                    [str(v).strip().casefold() for v in values] == header_signature:
                stats["repeated_header_rows"].append(number)
            loaded += 1
            yield number, values

    table = TableSource(name, headers, originals, [buffer[i][0] for i in header_rows] if position is not None else [],
                        confidence, rows, warnings, stats)
    return table


def _excel_tables(path: Path, limits: dict[str, int]) -> Iterator[TableSource]:
    from openpyxl import load_workbook

    from audit_agent.tools import office_file
    try:
        workbook = load_workbook(office_file.readable(path), read_only=True, data_only=True)
    except Exception as exc:
        raise LoadError(f"The workbook could not be opened ({type(exc).__name__}).") from exc
    try:
        for sheet in workbook.worksheets:
            table = _build(sheet.title, ((n, list(r)) for n, r in enumerate(
                sheet.iter_rows(min_row=1, values_only=True), 1)), limits)
            table.warnings.append(_warn(
                "cached_values", "Formula cells are read from the values saved in the file; formulas are not recalculated."))
            yield table
    finally:
        workbook.close()


def _legacy_tables(path: Path, limits: dict[str, int]) -> Iterator[TableSource]:
    from audit_agent.tools import parser
    workbook: Any = (parser._load_xlsb_workbook if path.suffix.lower() == ".xlsb" else parser._load_xls_workbook)(str(path))
    if isinstance(workbook, dict):
        raise LoadError(workbook.get("error", "The workbook could not be read."))
    try:
        for sheet in workbook.worksheets:
            table = _build(sheet.title, ((n, list(r)) for n, r in enumerate(sheet.iter_rows(values_only=True), 1)), limits)
            if getattr(sheet, "sheet_state", "visible") != "visible":
                table.warnings.append(_warn("hidden_sheet", f"The sheet {sheet.title} is hidden in the workbook."))
            yield table
    finally:
        workbook.close()


def _text_tables(path: Path, limits: dict[str, int], delimiter: str | None) -> Iterator[TableSource]:
    detected = detect_format(path)
    if delimiter is None:
        delimiter = "\t" if detected["detected"] == ".tsv" or path.suffix.lower() == ".tsv" else ","
        if detected["detected"] == ".csv":
            with path.open("rb") as handle:
                sample = handle.read(8192).decode("utf-8-sig", errors="replace")
            delimiter = max(",;|\t", key=sample.count) if sample.count(",") + sample.count(";") + \
                sample.count("|") + sample.count("\t") else ","
    if detected["detected"] in {".txt"} and path.suffix.lower() == ".txt":
        raise LoadError("This text file does not look like a table (no consistent delimiter).")
    warnings = []
    encoding = "utf-8-sig"
    try:
        path.read_bytes()[:2_000_000].decode("utf-8")
    except UnicodeDecodeError:
        encoding = "cp1252"
        warnings.append(_warn("encoding", "The file is not UTF-8; it was read as Windows-1252."))

    def source() -> Iterator[tuple[int, list[Any]]]:
        with path.open("r", encoding=encoding, newline="", errors="replace") as handle:
            for number, row in enumerate(csv.reader(handle, delimiter=delimiter), 1):
                yield number, row

    table = _build(path.stem, source(), limits)
    table.warnings += warnings
    yield table


def _json_tables(path: Path, limits: dict[str, int]) -> Iterator[TableSource]:
    suffix = path.suffix.lower()
    if path.stat().st_size > MAX_JSON_BYTES:
        raise LoadError("The JSON file is larger than 100 MB and cannot be loaded safely.")

    def records() -> Iterator[Any]:
        if suffix == ".jsonl":
            with path.open("r", encoding="utf-8-sig") as handle:
                for line in handle:
                    if line.strip():
                        yield json.loads(line)
            return
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            lists = [v for v in data.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
            data = lists[0] if len(lists) == 1 else [data]
        yield from data

    try:
        keys: list[str] = []
        sample = list(itertools.islice(records(), 5000))
    except (ValueError, OSError) as exc:
        raise LoadError(f"The JSON could not be read ({type(exc).__name__}).") from exc
    if not sample or not all(isinstance(item, dict) for item in sample):
        raise LoadError("The JSON does not contain a list of objects, so it is not a table.")
    for item in sample:
        for key in item:
            if key not in keys:
                keys.append(key)
    warnings = []
    nested = sorted({k for item in sample for k, v in item.items() if isinstance(v, (dict, list))})
    if nested:
        warnings.append(_warn("nested_values", "Nested objects and lists were kept as JSON text.", columns=nested))
    if len(sample) == 5000:
        warnings.append(_warn("keys_from_sample", "Column names come from the first 5,000 records; keys first "
                                                  "seen later are not shown as columns."))

    def source() -> Iterator[tuple[int, list[Any]]]:
        yield 1, list(keys)
        for number, item in enumerate(records(), 2):
            row = []
            for key in keys:
                value = item.get(key) if isinstance(item, dict) else None
                row.append(json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value)
            yield number, row

    table = _build(path.stem, source(), limits)
    table.warnings += warnings
    yield table


def iter_tables(path: str | Path, extension: str | None = None, rows: int = MAX_ROWS_PER_TABLE,
                columns: int = MAX_COLUMNS, delimiter: str | None = None) -> Iterator[TableSource]:
    """Yield each table in a file. Raises ``LoadError`` for anything that is not readable as a table."""
    file_path = Path(path)
    limits = {"rows": rows, "columns": columns}
    found = detect_format(file_path, extension or file_path.suffix)
    kind = found["effective"]
    if found["detected"] in {"corrupt", "empty", "unreadable", "binary", "encrypted", "zip", "ole"}:
        raise LoadError(found["detail"])
    if kind in NOT_SUPPORTED:
        raise LoadError(NOT_SUPPORTED[kind])
    if kind in EXCEL:
        yield from _excel_tables(file_path, limits)
    elif kind in LEGACY_EXCEL:
        yield from _legacy_tables(file_path, limits)
    elif kind in TEXT_TABLES:
        yield from _text_tables(file_path, limits, delimiter)
    elif kind in JSON_TABLES:
        yield from _json_tables(file_path, limits)
    else:
        raise LoadError(f"{kind or 'This file type'} cannot be read as a table.")
