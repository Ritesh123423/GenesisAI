"""Data collection and evidence chain-of-custody tools for audit workflows."""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

EVIDENCE_CATEGORIES: dict[str, str] = {
    ".pdf": "document_pdf",
    ".csv": "tabular_csv",
    ".tsv": "tabular_tsv",
    ".xlsx": "spreadsheet_excel",
    ".xls": "spreadsheet_excel",
    ".json": "structured_json",
    ".jsonl": "structured_jsonl",
    ".txt": "text_document",
    ".md": "text_document",
    ".log": "system_log",
}


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 digest of a file for audit chain-of-custody verification."""
    hasher = hashlib.sha256()
    with file_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def collect_evidence(
    directory: str,
    extensions: list[str] | None = None,
    recursive: bool = True,
    include_hashes: bool = True,
) -> dict[str, Any]:
    """Scan a directory to collect and catalog audit evidence files.

    Args:
        directory: Path to the folder containing audit evidence.
        extensions: Optional list of file extensions to include (e.g. [".pdf", ".csv"]).
        recursive: Whether to search subdirectories.
        include_hashes: Whether to compute SHA-256 hashes for chain-of-custody.

    Returns:
        Dictionary with summary counts and a list of cataloged evidence items.
    """
    root = Path(directory).expanduser().resolve()
    if not root.exists() or not root.is_dir():
        return {"error": f"Directory not found: {directory}", "files": [], "total_files": 0}

    allowed_exts = (
        {ext.lower() if ext.startswith(".") else f".{ext.lower()}" for ext in extensions}
        if extensions
        else set(EVIDENCE_CATEGORIES.keys())
    )

    iterator = root.rglob("*") if recursive else root.glob("*")
    evidence_items: list[dict[str, Any]] = []
    category_counts: dict[str, int] = {}

    for path in sorted(iterator):
        if not path.is_file():
            continue
        ext = path.suffix.lower()
        if ext not in allowed_exts:
            continue

        stat = path.stat()
        category = EVIDENCE_CATEGORIES.get(ext, "other")
        category_counts[category] = category_counts.get(category, 0) + 1

        item: dict[str, Any] = {
            "name": path.name,
            "path": str(path),
            "relative_path": str(path.relative_to(root)),
            "extension": ext,
            "category": category,
            "size_bytes": stat.st_size,
            "modified_utc": datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc).isoformat(),
        }
        if include_hashes:
            item["sha256"] = compute_sha256(path)
        evidence_items.append(item)

    return {
        "directory": str(root),
        "total_files": len(evidence_items),
        "category_counts": category_counts,
        "collected_at_utc": datetime.now(tz=timezone.utc).isoformat(),
        "files": evidence_items,
    }
