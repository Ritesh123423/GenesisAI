"""Register a table from an evidence file as a source dataset (idempotent per file version and sheet)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from audit_agent.data import loader
from audit_agent.data.store import DatasetStore
from audit_agent.data.values import encode_cell
from audit_agent.tools.format_detection import detect_format


def register_file(store: DatasetStore, *, item: dict[str, Any], path: Path, user_id: str,
                  sheets: list[str] | None = None) -> list[dict[str, Any]]:
    """Load every table in the file. Returns one entry per table: a dataset, or why it was not made."""
    outcomes: list[dict[str, Any]] = []
    found = detect_format(path, str(item.get("extension") or path.suffix))
    try:
        tables = loader.iter_tables(path, str(item.get("extension") or path.suffix))
        for table in tables:
            if sheets and table.name not in sheets:
                continue
            existing = store.find_source(item["engagement_id"], item["id"], str(item.get("sha256") or ""),
                                         table.name, loader.LOADER_VERSION)
            if existing:
                outcomes.append({"sheet": table.name, "status": "existing", "dataset": existing})
                continue
            if not table.headers:
                outcomes.append({"sheet": table.name, "status": "empty",
                                 "message": "This sheet has no values, so no dataset was created."})
                continue
            columns = [{"index": i, "name": name,
                        "original_name": table.original_headers[i] if i < len(table.original_headers) else None}
                       for i, name in enumerate(table.headers)]
            dataset_id = store.create(
                engagement_id=item["engagement_id"], org_id=item["org_id"], kind="source", name=_name(item, table),
                columns=table.headers, created_by=user_id, evidence_id=item["id"], sha256=item.get("sha256"),
                sheet=table.name, loader_version=loader.LOADER_VERSION,
                lineage=[{"operation": "load", "evidence_id": item["id"], "sha256": item.get("sha256"),
                          "sheet": table.name, "filename": item.get("original_filename")}])
            sheet_prefix = table.name
            written = store.append(dataset_id, len(table.headers), (
                (number, [encode_cell(v) for v in values], f"{sheet_prefix}!{number}")
                for number, values in table.rows()))
            stats = {k: v for k, v in table.stats.items() if not k.startswith("_")}
            warnings = list(table.warnings)
            if stats["empty_rows_skipped"]:
                warnings.append({"code": "empty_rows", "count": stats["empty_rows_skipped"],
                                 "message": f"{stats['empty_rows_skipped']} fully empty rows were not stored."})
            if stats["cells_beyond_header"]:
                warnings.append({"code": "cells_beyond_header", "count": stats["cells_beyond_header"],
                                 "message": "Some rows have values to the right of the last header column; "
                                            "those values were not loaded."})
            if stats["repeated_header_rows"]:
                warnings.append({"code": "repeated_header_rows", "rows": stats["repeated_header_rows"][:50],
                                 "count": len(stats["repeated_header_rows"]),
                                 "message": "The header row appears again inside the data. The rows are kept and flagged."})
            if stats["truncated"]:
                exact = stats["rows_not_loaded_exact"]
                warnings.append({"code": "rows_limit", "message": (
                    f"Only the first {written:,} rows were loaded; "
                    f"{'' if exact else 'at least '}{stats['rows_not_loaded']:,} more were not."),
                    "rows_loaded": written, "rows_not_loaded": stats["rows_not_loaded"]})
            status = "PARTIAL" if stats["truncated"] or stats["cells_beyond_header"] else "READY"
            store.finish(dataset_id, written, status, columns, {
                "format": {k: found[k] for k in ("declared", "detected", "effective", "matches_extension", "detail")},
                "filename": item.get("original_filename"),
                "header": {"rows": table.header_rows, "confidence": table.header_confidence,
                           "detected": bool(table.header_rows)},
                "scope": {"rows_loaded": written, "rows_not_loaded": stats["rows_not_loaded"],
                          "complete": not stats["truncated"]},
                "stats": stats, "warnings": warnings,
                "locations": "Excel cell positions are given as sheet and row number; the row is the source row.",
            })
            outcomes.append({"sheet": table.name, "status": "loaded", "dataset": store.get(dataset_id)})
    except loader.LoadError as exc:
        outcomes.append({"sheet": None, "status": "unsupported", "message": str(exc)})
    except Exception as exc:  # a damaged file must not stop other files
        outcomes.append({"sheet": None, "status": "failed",
                         "message": f"The file could not be read as a table ({type(exc).__name__})."})
    if not outcomes:
        outcomes.append({"sheet": None, "status": "empty", "message": "The file contains no tables."})
    return outcomes


def _name(item: dict[str, Any], table: loader.TableSource) -> str:
    stem = Path(str(item.get("original_filename") or "dataset")).stem
    return f"{stem} / {table.name}" if table.name and table.name != stem else stem


def register_pasted(store: DatasetStore, *, engagement_id: str, org_id: str, user_id: str, name: str, columns: list[str], rows: list[list[str]],
                    session_id: str | None = None) -> dict[str, Any]:
    """Store a table pasted in a chat message as a dataset of ``kind`` 'pasted' (no evidence file behind it; the origin is in its lineage and metadata)."""
    import hashlib
    digest = hashlib.sha256("\n".join(["|".join(columns)] + ["|".join(r) for r in rows]).encode()).hexdigest()
    dataset_id = store.create(
        engagement_id=engagement_id, org_id=org_id, kind="pasted", name=name, columns=columns, created_by=user_id, sha256=digest, sheet=None,
        loader_version="pasted-1", lineage=[{"operation": "pasted", "origin": "pasted_table", "session_id": session_id, "rows": len(rows), "sha256": digest}])
    width = len(columns)
    written = store.append(dataset_id, width, ((n, [encode_cell(v) for v in (list(r) + [""] * width)[:width]], f"pasted row {n}") for n, r in enumerate(rows, 1)))
    store.finish(dataset_id, written, "READY", [{"index": i, "name": c, "original_name": c} for i, c in enumerate(columns)], {
        "origin": "pasted_table", "filename": name, "header": {"rows": [1], "confidence": 1.0, "detected": True},
        "scope": {"rows_loaded": written, "rows_not_loaded": 0, "complete": True},
        "stats": {"empty_rows_skipped": 0, "rows_not_loaded": 0, "cells_beyond_header": 0, "repeated_header_rows": [], "truncated": False},
        "warnings": [{"code": "pasted_in_chat", "message": "This table was pasted in a chat message. It is not uploaded evidence and has no source file."}],
        "locations": "Rows are numbered in the order pasted."})
    return store.get(dataset_id)
