"""Local, versioned knowledge store backed by SQLite and FTS5."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STATUSES = {"PENDING", "APPROVED", "REJECTED", "DEPRECATED"}
SCOPES = {"GENERAL", "ENGAGEMENT"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class KnowledgeStore:
    """Knowledge CRUD, FTS search, lifecycle, provenance, versions and usage logs."""

    def __init__(self, db_path: str | Path = "./audit_output/knowledge.sqlite3") -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS knowledge_records (
                    id TEXT PRIMARY KEY, title TEXT NOT NULL, content TEXT NOT NULL,
                    category TEXT NOT NULL, status TEXT NOT NULL, scope TEXT NOT NULL,
                    engagement_id TEXT, provenance TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
                    duplicate_of TEXT, version INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS knowledge_versions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL,
                    version INTEGER NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL,
                    category TEXT NOT NULL, status TEXT NOT NULL, scope TEXT NOT NULL,
                    engagement_id TEXT, provenance TEXT NOT NULL, changed_at TEXT NOT NULL,
                    change_note TEXT NOT NULL DEFAULT '', UNIQUE(record_id, version)
                );
                CREATE TABLE IF NOT EXISTS knowledge_usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, record_id TEXT NOT NULL,
                    used_at TEXT NOT NULL, query TEXT NOT NULL, session_id TEXT,
                    engagement_id TEXT
                );
                CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts USING fts5(
                    record_id UNINDEXED, title, content, category, tokenize='unicode61'
                );
            """)

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.db_path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        return db

    @staticmethod
    def _record(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        item["provenance"] = json.loads(item["provenance"] or "{}")
        return item

    def create(self, *, title: str, content: str, category: str = "general", status: str = "PENDING",
               scope: str = "GENERAL", engagement_id: str | None = None,
               provenance: dict[str, Any] | None = None) -> dict[str, Any]:
        title, content = title.strip(), content.strip()
        status, scope = status.upper(), scope.upper()
        if not title or not content:
            raise ValueError("title and content are required")
        if status not in STATUSES or scope not in SCOPES:
            raise ValueError("invalid status or scope")
        if scope == "ENGAGEMENT" and not engagement_id:
            raise ValueError("engagement_id is required for engagement-scoped knowledge")
        prov = json.dumps(provenance or {}, sort_keys=True)
        now, rid = _now(), uuid.uuid4().hex
        with self._connect() as db:
            dup = db.execute("""SELECT id FROM knowledge_records WHERE lower(title)=lower(?)
                AND lower(content)=lower(?) AND category=? AND scope=?
                AND COALESCE(engagement_id,'')=COALESCE(?,'') LIMIT 1""",
                (title, content, category, scope, engagement_id)).fetchone()
            duplicate_of = dup["id"] if dup else None
            db.execute("""INSERT INTO knowledge_records VALUES (?,?,?,?,?,?,?,?,?,?,?,1)""",
                       (rid,title,content,category,status,scope,engagement_id,prov,now,now,duplicate_of))
            db.execute("INSERT INTO knowledge_versions(record_id,version,title,content,category,status,scope,engagement_id,provenance,changed_at,change_note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (rid,1,title,content,category,status,scope,engagement_id,prov,now,"created"))
            db.execute("INSERT INTO knowledge_fts(record_id,title,content,category) VALUES (?,?,?,?)",(rid,title,content,category))
            return self._record(db.execute("SELECT * FROM knowledge_records WHERE id=?",(rid,)).fetchone())

    def get(self, record_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row=db.execute("SELECT * FROM knowledge_records WHERE id=?",(record_id,)).fetchone()
            return self._record(row) if row else None

    def list(self, *, query: str = "", category: str = "", status: str = "", scope: str = "",
             engagement_id: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            params: list[Any] = []
            if query.strip():
                # Quote tokens to avoid exposing FTS operators as syntax errors.
                terms = [t.replace('"','') for t in query.split() if t.strip('"')]
                if terms:
                    match = " OR ".join('"'+t+'"' for t in terms)
                    sql="SELECT k.* FROM knowledge_fts f JOIN knowledge_records k ON k.id=f.record_id WHERE knowledge_fts MATCH ?"
                    params.append(match)
                else: sql="SELECT k.* FROM knowledge_records k WHERE 1=1"
            else: sql="SELECT k.* FROM knowledge_records k WHERE 1=1"
            for col,val in (("category",category),("status",status.upper()),("scope",scope.upper())):
                if val: sql += f" AND k.{col}=?"; params.append(val)
            if engagement_id is not None:
                sql += " AND (k.scope='GENERAL' OR (k.scope='ENGAGEMENT' AND k.engagement_id=?))"; params.append(engagement_id)
            elif scope.upper() != "ENGAGEMENT":
                sql += " AND k.scope='GENERAL'"
            sql += " ORDER BY CASE k.status WHEN 'APPROVED' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END, k.updated_at DESC LIMIT ?"
            params.append(max(1,min(int(limit),500)))
            return [self._record(r) for r in db.execute(sql,params).fetchall()]

    def update(self, record_id: str, changes: dict[str, Any], change_note: str = "updated") -> dict[str, Any] | None:
        allowed={"title","content","category","status","scope","engagement_id","provenance"}
        changes={k:v for k,v in changes.items() if k in allowed}
        if "status" in changes: changes["status"]=str(changes["status"]).upper()
        if "scope" in changes: changes["scope"]=str(changes["scope"]).upper()
        if changes.get("status", "PENDING") not in STATUSES or changes.get("scope", "GENERAL") not in SCOPES:
            raise ValueError("invalid status or scope")
        with self._connect() as db:
            row=db.execute("SELECT * FROM knowledge_records WHERE id=?",(record_id,)).fetchone()
            if not row: return None
            old=self._record(row); new={**old,**changes}
            if not new["title"].strip() or not new["content"].strip(): raise ValueError("title and content are required")
            if new["scope"]=="ENGAGEMENT" and not new.get("engagement_id"): raise ValueError("engagement_id is required for engagement-scoped knowledge")
            version=old["version"]+1; now=_now(); prov=json.dumps(new["provenance"],sort_keys=True)
            db.execute("""UPDATE knowledge_records SET title=?,content=?,category=?,status=?,scope=?,engagement_id=?,provenance=?,updated_at=?,version=? WHERE id=?""",
                       (new["title"],new["content"],new["category"],new["status"],new["scope"],new.get("engagement_id"),prov,now,version,record_id))
            db.execute("INSERT INTO knowledge_versions(record_id,version,title,content,category,status,scope,engagement_id,provenance,changed_at,change_note) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (record_id,version,new["title"],new["content"],new["category"],new["status"],new["scope"],new.get("engagement_id"),prov,now,change_note))
            db.execute("DELETE FROM knowledge_fts WHERE record_id=?",(record_id,))
            db.execute("INSERT INTO knowledge_fts(record_id,title,content,category) VALUES (?,?,?,?)",(record_id,new["title"],new["content"],new["category"]))
            return self._record(db.execute("SELECT * FROM knowledge_records WHERE id=?",(record_id,)).fetchone())

    def delete(self, record_id: str) -> bool:
        with self._connect() as db:
            db.execute("DELETE FROM knowledge_fts WHERE record_id=?",(record_id,))
            return db.execute("DELETE FROM knowledge_records WHERE id=?",(record_id,)).rowcount > 0

    def versions(self, record_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM knowledge_versions WHERE record_id=? ORDER BY version DESC",(record_id,))]

    def log_usage(self, record_id: str, query: str, session_id: str | None = None, engagement_id: str | None = None) -> None:
        with self._connect() as db:
            db.execute("INSERT INTO knowledge_usage_logs(record_id,used_at,query,session_id,engagement_id) VALUES (?,?,?,?,?)",(record_id,_now(),query,session_id,engagement_id))
