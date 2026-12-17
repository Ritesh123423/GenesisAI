"""SQLite store for datasets, their rows, and the operations that produced them.

A separate database (``datasets.sqlite3``): the platform database is untouched.
Rows live in one table per dataset so large tables stream without loading
into memory. Source datasets are written once and never modified.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Iterator

_ID = re.compile(r"^[0-9a-f]{12}$")
BATCH = 5000


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class DatasetStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with closing(self._connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS datasets (
                    id TEXT PRIMARY KEY, engagement_id TEXT NOT NULL, org_id TEXT NOT NULL, kind TEXT NOT NULL,
                    name TEXT NOT NULL, evidence_id TEXT, sha256 TEXT, sheet TEXT, loader_version TEXT,
                    parent_ids TEXT NOT NULL DEFAULT '[]', version INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT, created_at TEXT NOT NULL, row_count INTEGER NOT NULL DEFAULT 0,
                    column_count INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'LOADING',
                    columns_json TEXT NOT NULL DEFAULT '[]', meta_json TEXT NOT NULL DEFAULT '{}',
                    profile_json TEXT, profile_at TEXT, lineage_json TEXT NOT NULL DEFAULT '[]'
                );
                CREATE INDEX IF NOT EXISTS datasets_engagement ON datasets(engagement_id, created_at);
                CREATE UNIQUE INDEX IF NOT EXISTS datasets_source ON datasets(engagement_id, evidence_id, sha256, sheet, loader_version)
                    WHERE kind='source';
                CREATE TABLE IF NOT EXISTS operations (
                    id TEXT PRIMARY KEY, engagement_id TEXT NOT NULL, kind TEXT NOT NULL, inputs_json TEXT NOT NULL,
                    outputs_json TEXT NOT NULL, spec_json TEXT NOT NULL, summary_json TEXT NOT NULL,
                    status TEXT NOT NULL, warnings_json TEXT NOT NULL, created_by TEXT, created_at TEXT NOT NULL,
                    duration_ms INTEGER
                );
                CREATE INDEX IF NOT EXISTS operations_engagement ON operations(engagement_id, created_at);
                CREATE TABLE IF NOT EXISTS proposals (
                    id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, engagement_id TEXT NOT NULL, plan_json TEXT NOT NULL,
                    status TEXT NOT NULL, created_by TEXT, created_at TEXT NOT NULL, applied_operation_id TEXT
                );
                CREATE TABLE IF NOT EXISTS matches (
                    comparison_id TEXT NOT NULL, ordinal INTEGER NOT NULL, category TEXT NOT NULL,
                    left_row INTEGER, right_row INTEGER, method TEXT, score REAL, fields_json TEXT,
                    differences_json TEXT, note TEXT
                );
                CREATE INDEX IF NOT EXISTS matches_comparison ON matches(comparison_id, category, ordinal);
            """)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    @staticmethod
    def rows_table(dataset_id: str) -> str:
        if not _ID.match(dataset_id):
            raise ValueError("Invalid dataset identifier.")
        return f"rows_{dataset_id}"

    # ------------------------------------------------------------- datasets

    def create(self, *, engagement_id: str, org_id: str, kind: str, name: str, columns: list[str],
               created_by: str | None, evidence_id: str | None = None, sha256: str | None = None,
               sheet: str | None = None, loader_version: str | None = None, parent_ids: list[str] | None = None,
               version: int = 1, lineage: list[dict[str, Any]] | None = None,
               meta: dict[str, Any] | None = None) -> str:
        dataset_id = new_id()
        table = self.rows_table(dataset_id)
        names = ", ".join(f"c{i}" for i in range(len(columns)))
        with self._lock, closing(self._connect()) as db, db:
            db.execute(f"CREATE TABLE {table} (r INTEGER PRIMARY KEY, {names + ', ' if names else ''}_src TEXT)")
            db.execute(
                "INSERT INTO datasets(id, engagement_id, org_id, kind, name, evidence_id, sha256, sheet, loader_version, "
                "parent_ids, version, created_by, created_at, column_count, status, columns_json, meta_json, lineage_json) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (dataset_id, engagement_id, org_id, kind, name, evidence_id, sha256, sheet, loader_version,
                 json.dumps(parent_ids or []), version, created_by, _now(), len(columns), "LOADING",
                 json.dumps([{"index": i, "name": n} for i, n in enumerate(columns)]),
                 json.dumps(meta or {}, default=str), json.dumps(lineage or [], default=str)))
        return dataset_id

    def append(self, dataset_id: str, columns: int, rows: Iterable[tuple[int, list[Any], str | None]]) -> int:
        """Write ``(row_number, values, source)`` tuples in batches; returns rows written."""
        table = self.rows_table(dataset_id)
        marks = ",".join("?" for _ in range(columns + 2))
        sql = f"INSERT INTO {table} VALUES ({marks})"
        written = 0
        batch: list[tuple[Any, ...]] = []
        with self._lock, closing(self._connect()) as db:
            for number, values, source in rows:
                batch.append((number, *values, source))
                if len(batch) >= BATCH:
                    db.executemany(sql, batch)
                    written += len(batch)
                    batch = []
            if batch:
                db.executemany(sql, batch)
                written += len(batch)
            db.commit()
        return written

    def finish(self, dataset_id: str, rows: int, status: str, columns: list[dict[str, Any]] | None = None,
               meta: dict[str, Any] | None = None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            if columns is not None:
                db.execute("UPDATE datasets SET columns_json=? WHERE id=?", (json.dumps(columns, default=str), dataset_id))
            if meta is not None:
                db.execute("UPDATE datasets SET meta_json=? WHERE id=?", (json.dumps(meta, default=str), dataset_id))
            db.execute("UPDATE datasets SET row_count=?, status=? WHERE id=?", (rows, status, dataset_id))

    def set_profile(self, dataset_id: str, profile: dict[str, Any], columns: list[dict[str, Any]]) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("UPDATE datasets SET profile_json=?, profile_at=?, columns_json=? WHERE id=?",
                       (json.dumps(profile, default=str), _now(), json.dumps(columns, default=str), dataset_id))

    @staticmethod
    def _dataset(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key in ("parent_ids", "columns_json", "meta_json", "lineage_json", "profile_json"):
            if key in data:
                text = data.pop(key)
                data[key.replace("_json", "")] = json.loads(text) if text else None
        return data

    def get(self, dataset_id: str) -> dict[str, Any] | None:
        if not _ID.match(dataset_id or ""):
            return None
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM datasets WHERE id=?", (dataset_id,)).fetchone()
        return self._dataset(row) if row else None

    def find_source(self, engagement_id: str, evidence_id: str, sha256: str, sheet: str,
                    loader_version: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM datasets WHERE engagement_id=? AND kind='source' AND evidence_id=? "
                             "AND sha256=? AND sheet=? AND loader_version=?",
                             (engagement_id, evidence_id, sha256, sheet, loader_version)).fetchone()
        return self._dataset(row) if row else None

    def list(self, engagement_id: str, kind: str | None = None, offset: int = 0, limit: int = 50,
             evidence_id: str | None = None) -> tuple[list[dict[str, Any]], int]:
        where, args = "engagement_id=?", [engagement_id]
        if kind:
            where += " AND kind=?"
            args.append(kind)
        if evidence_id:
            where += " AND evidence_id=?"
            args.append(evidence_id)
        with closing(self._connect()) as db:
            total = db.execute(f"SELECT COUNT(*) FROM datasets WHERE {where}", args).fetchone()[0]
            rows = db.execute(f"SELECT * FROM datasets WHERE {where} ORDER BY created_at DESC, id LIMIT ? OFFSET ?",
                              (*args, limit, offset)).fetchall()
        return [self._dataset(row) for row in rows], total

    # ----------------------------------------------------------------- rows

    def iter_rows(self, dataset_id: str, columns: list[int] | None = None, order: bool = True) -> Iterator[tuple[int, list[Any]]]:
        """Stream ``(row_number, values)``; ``columns`` selects stored column positions."""
        table = self.rows_table(dataset_id)
        names = "r" + "".join(f", c{i}" for i in columns) if columns is not None else "*"
        sql = f"SELECT {names} FROM {table}" + (" ORDER BY r" if order else "")
        with closing(self._connect()) as db:
            cursor = db.execute(sql)
            width = len(columns) if columns is not None else None
            for row in cursor:
                values = list(row)
                if columns is None:
                    yield values[0], values[1:-1]
                else:
                    yield values[0], values[1:1 + width]

    def page(self, dataset_id: str, offset: int, limit: int, columns: list[int] | None = None) -> list[dict[str, Any]]:
        table = self.rows_table(dataset_id)
        names = "r, " + ", ".join(f"c{i}" for i in columns) + ", _src" if columns is not None else "*"
        with closing(self._connect()) as db:
            rows = db.execute(f"SELECT {names} FROM {table} ORDER BY r LIMIT ? OFFSET ?", (limit, offset)).fetchall()
        out = []
        for row in rows:
            values = list(row)
            out.append({"row": values[0], "values": values[1:-1], "source": values[-1]})
        return out

    def count_rows(self, dataset_id: str) -> int:
        with closing(self._connect()) as db:
            return db.execute(f"SELECT COUNT(*) FROM {self.rows_table(dataset_id)}").fetchone()[0]

    # ----------------------------------------------------------- operations

    def record(self, *, engagement_id: str, kind: str, inputs: list[str], outputs: list[str], spec: dict[str, Any],
               summary: dict[str, Any], status: str, warnings: list[Any], created_by: str | None,
               duration_ms: int | None = None, operation_id: str | None = None) -> str:
        operation_id = operation_id or new_id()
        with self._lock, closing(self._connect()) as db, db:
            db.execute("INSERT INTO operations VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                       (operation_id, engagement_id, kind, json.dumps(inputs), json.dumps(outputs),
                        json.dumps(spec, default=str), json.dumps(summary, default=str), status,
                        json.dumps(warnings, default=str), created_by, _now(), duration_ms))
        return operation_id

    def operation(self, operation_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM operations WHERE id=?", (operation_id,)).fetchone()
        return self._operation(row) if row else None

    @staticmethod
    def _operation(row: sqlite3.Row) -> dict[str, Any]:
        data = dict(row)
        for key in ("inputs_json", "outputs_json", "spec_json", "summary_json", "warnings_json"):
            data[key.replace("_json", "")] = json.loads(data.pop(key))
        return data

    def operations(self, engagement_id: str, kind: str | None = None, offset: int = 0,
                   limit: int = 50) -> tuple[list[dict[str, Any]], int]:
        where, args = "engagement_id=?", [engagement_id]
        if kind:
            where += " AND kind=?"
            args.append(kind)
        with closing(self._connect()) as db:
            total = db.execute(f"SELECT COUNT(*) FROM operations WHERE {where}", args).fetchone()[0]
            rows = db.execute(f"SELECT * FROM operations WHERE {where} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                              (*args, limit, offset)).fetchall()
        return [self._operation(row) for row in rows], total

    # ------------------------------------------------------------ proposals

    def save_proposal(self, dataset_id: str, engagement_id: str, plan: dict[str, Any], created_by: str | None) -> str:
        proposal_id = new_id()
        with self._lock, closing(self._connect()) as db, db:
            db.execute("INSERT INTO proposals VALUES (?,?,?,?,?,?,?,?)",
                       (proposal_id, dataset_id, engagement_id, json.dumps(plan, default=str), "PROPOSED",
                        created_by, _now(), None))
        return proposal_id

    def proposal(self, proposal_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM proposals WHERE id=?", (proposal_id,)).fetchone()
        if not row:
            return None
        data = dict(row)
        data["plan"] = json.loads(data.pop("plan_json"))
        return data

    def mark_proposal(self, proposal_id: str, status: str, operation_id: str | None) -> None:
        with self._lock, closing(self._connect()) as db, db:
            db.execute("UPDATE proposals SET status=?, applied_operation_id=? WHERE id=?", (status, operation_id, proposal_id))

    # -------------------------------------------------------------- matches

    def save_matches(self, comparison_id: str, matches: Iterable[dict[str, Any]]) -> int:
        count = 0
        with self._lock, closing(self._connect()) as db:
            batch = []
            for ordinal, match in enumerate(matches):
                batch.append((comparison_id, ordinal, match["category"], match.get("left_row"), match.get("right_row"),
                              match.get("method"), match.get("score"), json.dumps(match.get("fields") or {}, default=str),
                              json.dumps(match.get("differences") or [], default=str), match.get("note")))
                if len(batch) >= BATCH:
                    db.executemany("INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                    count += len(batch)
                    batch = []
            if batch:
                db.executemany("INSERT INTO matches VALUES (?,?,?,?,?,?,?,?,?,?)", batch)
                count += len(batch)
            db.commit()
        return count

    def matches(self, comparison_id: str, category: str | None, offset: int, limit: int) -> tuple[list[dict[str, Any]], int]:
        where, args = "comparison_id=?", [comparison_id]
        if category:
            where += " AND category=?"
            args.append(category)
        with closing(self._connect()) as db:
            total = db.execute(f"SELECT COUNT(*) FROM matches WHERE {where}", args).fetchone()[0]
            rows = db.execute(f"SELECT * FROM matches WHERE {where} ORDER BY ordinal LIMIT ? OFFSET ?",
                              (*args, limit, offset)).fetchall()
        out = []
        for row in rows:
            item = dict(row)
            item["fields"] = json.loads(item.pop("fields_json") or "{}")
            item["differences"] = json.loads(item.pop("differences_json") or "[]")
            out.append(item)
        return out, total
