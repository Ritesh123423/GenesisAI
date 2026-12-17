"""Persistent store of document extractions and their searchable passages.

Holds the ``DocumentReadResult`` v1.0 dictionary produced by the existing
extractor, keyed to the evidence file it came from, in a separate local SQLite
database. It performs no authorisation of its own: callers must have obtained
the evidence record through the evidence service first, and searches are always
limited to one engagement.
"""

from __future__ import annotations

import json
import os
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from audit_agent.agent import retrieval
from audit_agent.tools.document_intelligence import CONTRACT_VERSION

# Change when passage splitting changes, so stored passages are rebuilt.
INDEX_VERSION = f"{CONTRACT_VERSION}/passages-1"
MAX_PAYLOAD_BYTES = 40 * 1024 * 1024


class DocumentIndex:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS documents (
                    evidence_id TEXT PRIMARY KEY, engagement_id TEXT NOT NULL, org_id TEXT NOT NULL,
                    sha256 TEXT NOT NULL, file_size INTEGER NOT NULL, file_mtime_ns INTEGER NOT NULL,
                    index_version TEXT NOT NULL, filename TEXT NOT NULL, document_type TEXT NOT NULL,
                    extraction_status TEXT NOT NULL, extraction_method TEXT NOT NULL,
                    pages INTEGER, passages INTEGER NOT NULL, tables INTEGER NOT NULL,
                    warnings INTEGER NOT NULL, payload BLOB NOT NULL, indexed_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS documents_engagement ON documents(engagement_id);
                CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
                    text, evidence_id UNINDEXED, engagement_id UNINDEXED, passage_id UNINDEXED,
                    page UNINDEXED, sheet UNINDEXED, row_number UNINDEXED, paragraph UNINDEXED,
                    section UNINDEXED, tokenize='unicode61'
                );
            """)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def _identity(item: dict[str, Any]) -> tuple[str, int, int] | None:
        try:
            info = Path(item["stored_path"]).stat()
            return str(item.get("sha256") or ""), info.st_size, info.st_mtime_ns
        except (KeyError, OSError, TypeError):
            return None

    def get(self, item: dict[str, Any]) -> dict[str, Any] | None:
        """The stored extraction, only if it still describes this exact file."""
        identity = self._identity(item)
        if identity is None:
            return None
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT payload FROM documents WHERE evidence_id=? AND engagement_id=? AND sha256=? "
                "AND file_size=? AND file_mtime_ns=? AND index_version=?",
                (str(item["id"]), str(item.get("engagement_id") or ""), *identity, INDEX_VERSION)).fetchone()
        if row is None:
            return None
        try:
            document = json.loads(zlib.decompress(row["payload"]).decode("utf-8"))
        except (ValueError, zlib.error, UnicodeDecodeError):
            return None
        return document if isinstance(document, dict) else None

    def put(self, item: dict[str, Any], document: dict[str, Any]) -> bool:
        identity = self._identity(item)
        if identity is None:
            return False
        try:
            encoded = json.dumps(document, ensure_ascii=False, default=str).encode("utf-8")
        except (TypeError, ValueError):
            return False
        if len(encoded) > MAX_PAYLOAD_BYTES:
            return False
        metadata = document.get("metadata") or {}
        passages = retrieval.passages_from(document)
        evidence_id, engagement_id = str(item["id"]), str(item.get("engagement_id") or "")
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM passages WHERE evidence_id=?", (evidence_id,))
            db.execute(
                "INSERT OR REPLACE INTO documents VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (evidence_id, engagement_id, str(item.get("org_id") or ""), *identity, INDEX_VERSION,
                 str(item.get("original_filename") or ""), str(metadata.get("document_type") or "unknown"),
                 str(metadata.get("extraction_status") or "FAILED"),
                 str(metadata.get("extraction_method") or "unknown"),
                 max((p.page or 0 for p in passages), default=0) or None, len(passages),
                 len(document.get("tables") or []), len(document.get("warnings") or []),
                 zlib.compress(encoded, 6), datetime.now(tz=timezone.utc).isoformat()))
            db.executemany(
                "INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?)",
                [(p.text, evidence_id, engagement_id, p.id, p.page, p.sheet, p.row, p.paragraph, p.section)
                 for p in passages])
        return True

    def inventory(self, engagement_id: str) -> dict[str, dict[str, Any]]:
        """Index facts per evidence ID (no document content)."""
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT evidence_id, sha256, index_version, document_type, extraction_status, extraction_method, "
                "pages, passages, tables, warnings, indexed_at FROM documents WHERE engagement_id=?",
                (engagement_id,)).fetchall()
        return {row["evidence_id"]: dict(row) for row in rows}

    def search(self, engagement_id: str, query: str, evidence_ids: list[str], page: int | None = None,
               limit: int = 20) -> list[dict[str, Any]]:
        """Passages from the given evidence of one engagement that match the words in ``query``.

        With a page and no query, returns that page's passages in order.
        """
        terms = retrieval.prompt_terms(query)
        if not evidence_ids or (not terms and page is None):
            return []
        marks = ",".join("?" for _ in evidence_ids)
        sql = ("SELECT evidence_id, passage_id, page, sheet, row_number, paragraph, section, text FROM passages "
               f"WHERE engagement_id=? AND evidence_id IN ({marks})")
        parameters: list[Any] = [engagement_id, *evidence_ids]
        order = " ORDER BY evidence_id, rowid"
        if terms:
            sql += " AND passages MATCH ?"
            # Quoted terms: user text is never interpreted as query syntax.
            parameters.append(" OR ".join('"' + term.replace('"', "") + '"' for term in terms))
            order = " ORDER BY bm25(passages)"
        if page is not None:
            sql += " AND page=?"
            parameters.append(page)
        with closing(self._connect()) as db:
            rows = db.execute(sql + order + " LIMIT ?", (*parameters, max(1, min(limit, 50)))).fetchall()
        return [{"evidence_id": row["evidence_id"], "passage_id": row["passage_id"], "page": row["page"],
                 "sheet": row["sheet"], "row": row["row_number"], "paragraph": row["paragraph"],
                 "section": row["section"], "text": row["text"]} for row in rows]

    def remove(self, evidence_id: str) -> None:
        with closing(self._connect()) as db, db:
            db.execute("DELETE FROM passages WHERE evidence_id=?", (evidence_id,))
            db.execute("DELETE FROM documents WHERE evidence_id=?", (evidence_id,))
