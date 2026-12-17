"""Engagement-scoped document inventory, indexing and search.

Every method takes the signed-in user and obtains evidence through the evidence
service, which enforces engagement access, before touching the index.
Callers are responsible for restricting these methods to the audit team.
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
from pathlib import Path
from typing import Any

from audit_agent.agent import comparison, retrieval
from audit_agent.agent.document_index import INDEX_VERSION, DocumentIndex
from audit_agent.tools import document_intelligence
from audit_agent.tools.clause_candidates import PREFIX, enrich
from audit_agent.tools.format_detection import detect_format

MAX_INDEX_PER_REQUEST = 20
MAX_COMPARE = 8


class DocumentService:
    def __init__(self, evidence: Any, output_dir: str | Path) -> None:
        self.evidence = evidence
        self.index = DocumentIndex(Path(output_dir) / "document_index.sqlite3")

    def _items(self, engagement_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
        """Evidence the user may use: in this engagement and not retired."""
        return self.evidence.list_evidence(engagement_id, user)

    def _item(self, engagement_id: str, evidence_id: str, user: dict[str, Any]) -> dict[str, Any]:
        item = next((row for row in self._items(engagement_id, user) if row["id"] == evidence_id), None)
        if item is None:
            raise LookupError("Evidence not found in this engagement.")
        return item

    def _source_path(self, item: dict[str, Any]) -> Path:
        """The stored original, which must lie inside this engagement's evidence folder."""
        root = (Path(self.evidence.storage_root) / str(item["org_id"]) / str(item["engagement_id"])).resolve()
        source = Path(item["stored_path"]).resolve(strict=True)
        source.relative_to(root)
        return source

    def extract(self, item: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
        """The stored extraction for an authorised evidence item, building it if needed."""
        stored = self.index.get(item)
        if stored is not None:
            return stored
        source = path or self._source_path(item)
        found = detect_format(source, str(item.get("extension") or Path(source).suffix))
        arguments = {"evidence_id": str(item.get("id") or ""),
                     "original_filename": str(item.get("original_filename") or ""),
                     "file_hash": item.get("sha256"),
                     "version": int(item["version"]) if item.get("version") is not None else None}
        if found["effective"] != found["declared"]:
            # Read the file as what it is, from a temporary copy; the original is untouched.
            with tempfile.TemporaryDirectory(prefix="genesis-format-") as folder:
                copy = Path(folder) / f"source{found['effective']}"
                shutil.copyfile(source, copy)
                result = document_intelligence.read_document_intelligence(copy, **arguments)
        else:
            result = document_intelligence.read_document_intelligence(source, **arguments)
        document = result.to_dict()
        if not found["matches_extension"]:
            document["warnings"] = [{
                "code": "format_mismatch", "severity": "warning", "source_location": None,
                "message": f"The file is named {found['declared'] or 'without an extension'} but its content is: "
                           f"{found['detail']}"}] + list(document.get("warnings") or [])
        document["detected_format"] = found
        document = enrich(document)
        self.index.put(item, document)
        return document

    def download(self, engagement_id: str, user: dict[str, Any], evidence_id: str) -> tuple[Path, dict[str, Any]]:
        """The stored original, only if it still matches its recorded hash."""
        item = self._item(engagement_id, evidence_id, user)
        source = self._source_path(item)
        digest = hashlib.sha256()
        with source.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        if digest.hexdigest() != item.get("sha256"):
            raise ValueError("The stored file no longer matches its recorded hash, so it was not released.")
        return source, item

    def compare(self, engagement_id: str, user: dict[str, Any], evidence_ids: list[str],
                items: list[str] | None = None) -> dict[str, Any]:
        wanted = list(dict.fromkeys(evidence_ids))
        if not 2 <= len(wanted) <= MAX_COMPARE:
            raise ValueError(f"Select between 2 and {MAX_COMPARE} documents to compare.")
        unknown_items = [key for key in items or [] if key not in retrieval.ITEMS]
        if unknown_items:
            raise ValueError(f"Unknown comparison items: {', '.join(unknown_items)}")
        entries = []
        failed: list[tuple[str, str]] = []
        for evidence_id in wanted:
            item = self._item(engagement_id, evidence_id, user)
            try:
                entries.append((evidence_id, item["original_filename"], self.extract(item)))
            except Exception:
                entries.append((evidence_id, item["original_filename"], {}))
                failed.append((evidence_id, item["original_filename"]))
        return comparison.compare(entries, items)

    def format_of(self, item: dict[str, Any]) -> dict[str, Any] | None:
        try:
            return detect_format(self._source_path(item), str(item.get("extension") or ""))
        except (OSError, ValueError, KeyError):
            return None

    def inventory(self, engagement_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
        indexed = self.index.inventory(engagement_id)
        rows = []
        for item in self._items(engagement_id, user):
            entry = indexed.get(item["id"])
            current = bool(entry and entry["sha256"] == item.get("sha256")
                           and entry["index_version"] == INDEX_VERSION)
            facts = entry if current else {}
            rows.append({
                "evidence_id": item["id"], "filename": item["original_filename"], "extension": item["extension"],
                "processing_status": item.get("processing_status"), "indexed": current,
                "document_type": facts.get("document_type") or (item.get("metadata") or {}).get("document_type"),
                "extraction_status": facts.get("extraction_status"),
                "extraction_method": facts.get("extraction_method"), "pages": facts.get("pages"),
                "passages": facts.get("passages"), "tables": facts.get("tables"),
                "warnings": facts.get("warnings"), "indexed_at": facts.get("indexed_at"),
                "format": self.format_of(item), "size_bytes": item.get("size_bytes"),
                "sha256": item.get("sha256"), "version": item.get("version"),
                "uploaded_at": item.get("uploaded_at"),
            })
        return rows

    def index_documents(self, engagement_id: str, user: dict[str, Any],
                        evidence_ids: list[str] | None = None) -> list[dict[str, Any]]:
        """Extract and store the named (or all unindexed) documents, reporting each outcome."""
        items = self._items(engagement_id, user)
        by_id = {item["id"]: item for item in items}
        if evidence_ids is None:
            current = {row["evidence_id"] for row in self.inventory(engagement_id, user) if row["indexed"]}
            wanted = [item["id"] for item in items if item["id"] not in current]
        else:
            unknown = [eid for eid in evidence_ids if eid not in by_id]
            if unknown:
                raise LookupError("Evidence not found in this engagement.")
            wanted = list(dict.fromkeys(evidence_ids))
        results = []
        for position, evidence_id in enumerate(wanted):
            item = by_id[evidence_id]
            entry = {"evidence_id": evidence_id, "filename": item["original_filename"]}
            if position >= MAX_INDEX_PER_REQUEST:
                results.append({**entry, "status": "skipped", "reason_code": "turn_document_limit"})
                continue
            try:
                document = self.extract(item)
                status = str((document.get("metadata") or {}).get("extraction_status") or "FAILED")
                results.append({**entry, "status": "failed" if status in {"FAILED", "UNSUPPORTED"} else "indexed",
                                "extraction_status": status,
                                "warnings": [w.get("message") for w in (document.get("warnings") or [])[:5]]})
            except Exception as exc:  # one unreadable file must not stop the others
                results.append({**entry, "status": "failed", "reason_code": "extraction_failed",
                                "error": f"The file could not be read ({type(exc).__name__})."})
        return results

    def detail(self, engagement_id: str, user: dict[str, Any], evidence_id: str) -> dict[str, Any]:
        item = self._item(engagement_id, evidence_id, user)
        document = self.extract(item)
        candidates = document.get("field_candidates") or []
        return {
            "evidence_id": evidence_id, "filename": item["original_filename"],
            "format": document.get("detected_format") or self.format_of(item),
            "contract_version": (document.get("metadata") or {}).get("contract_version"),
            "metadata": document.get("metadata") or {},
            "clause_candidates": [c for c in candidates if str(c.get("field_name", "")).startswith(PREFIX)],
            "field_candidates": [c for c in candidates if not str(c.get("field_name", "")).startswith(PREFIX)][:200],
            "field_candidate_count": len(candidates),
            "tables": [{"name": t.get("name"), "headers": t.get("headers"), "rows": len(t.get("rows") or []),
                        "source_location": t.get("source_location")} for t in (document.get("tables") or [])[:50]],
            "sections": len(document.get("sections") or []),
            "warnings": document.get("warnings") or [],
            "validations": (document.get("validations") or [])[:100],
        }

    def search(self, engagement_id: str, user: dict[str, Any], query: str, evidence_id: str | None = None,
               page: int | None = None, limit: int = 20) -> dict[str, Any]:
        """Search indexed passages. Documents not yet indexed are reported, not searched."""
        inventory = self.inventory(engagement_id, user)
        if evidence_id:
            inventory = [row for row in inventory if row["evidence_id"] == evidence_id]
            if not inventory:
                raise LookupError("Evidence not found in this engagement.")
        searched = [row["evidence_id"] for row in inventory if row["indexed"]]
        names = {row["evidence_id"]: row["filename"] for row in inventory}
        results = self.index.search(engagement_id, query, searched, page, limit)
        return {
            "query": query, "page": page,
            "results": [{**row, "filename": names.get(row["evidence_id"])} for row in results],
            "searched_documents": len(searched),
            "not_searched": [{"evidence_id": row["evidence_id"], "filename": row["filename"],
                              "reason_code": "not_indexed"} for row in inventory if not row["indexed"]],
        }
