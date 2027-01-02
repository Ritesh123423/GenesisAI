"""Local, versioned knowledge store backed by SQLite and FTS5."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Words of a question that say nothing about its subject, in English and in Hinglish.
STOPWORDS = frozenset("""
a about above after again all also am an and any are as at be been before being below between both but by calculate calculated can cannot could did do does doing done
decide define definition describe discuss during each every explain few for from further get give given had has have having he her here him his how i if in into is it its just kindly know let like
make many may me mean means might more most much must my need no not now of on once only or other our out over please pls put same shall she should
show so some such tell than that the their them then there these they this those through to too under until up us use very want was we were what when
where which while who whom whose why will with would yes you your hello hey namaste ok okay thank thanks welcome
aap aur bata batao bataiye bhi chahiye de do ek hai hain ham hamein hi ho hoga hona hota hote hoti hum hume ismein iska iske iski isme jab jaise
ka kab kaise kar karna karne kare karein karo karta karte kaun kaunsa kaunse kaunsi ke ki kis kisi kitna kitne kitni ko koi kya kyu kyun liye main matlab mein mera mere
mujhe na nahi ne padega padta par pe pehle samjhao se tha the ti to toh tum uska uske uski unka wala wale woh ya yah ye yeh
""".split())


def telling(text: str) -> list[str]:
    """The words of a question that say what it is about, each once, as they were written."""
    words = (w.strip(".,;:!?()[]{}\"'“”‘’…-") for w in str(text or "").split())
    return [w for w in dict.fromkeys(words) if w and w.casefold() not in STOPWORDS]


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
                    duplicate_of TEXT, version INTEGER NOT NULL DEFAULT 1,
                    created_by TEXT NOT NULL DEFAULT '', edited_by TEXT NOT NULL DEFAULT ''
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

            there = {row["name"] for row in db.execute("PRAGMA table_info(knowledge_records)")}
            for column in ("created_by", "edited_by"):       # a register made before anybody's name was kept
                if column not in there:
                    db.execute(f"ALTER TABLE knowledge_records ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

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
               provenance: dict[str, Any] | None = None, created_by: str = "") -> dict[str, Any]:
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
            db.execute("""INSERT INTO knowledge_records(id,title,content,category,status,scope,engagement_id,provenance,created_at,updated_at,duplicate_of,version,created_by)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                       (rid,title,content,category,status,scope,engagement_id,prov,now,now,duplicate_of,created_by))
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
            best = ""
            if query.strip():
                # Quote tokens to avoid exposing FTS operators as syntax errors.
                terms = [t.replace('"', '') for t in telling(query) if any(c.isalnum() for c in t)]
                if not terms:
                    return []                        # nothing but "what is the": no record is about that
                sql = "SELECT k.* FROM knowledge_fts f JOIN knowledge_records k ON k.id=f.record_id WHERE knowledge_fts MATCH ?"
                params.append(" OR ".join('"' + t + '"' for t in terms))
                best = "bm25(knowledge_fts), "       # the smaller, the better the match
            else: sql="SELECT k.* FROM knowledge_records k WHERE 1=1"
            for col,val in (("category",category),("status",status.upper()),("scope",scope.upper())):
                if val: sql += f" AND k.{col}=?"; params.append(val)
            if engagement_id is not None:
                sql += " AND (k.scope='GENERAL' OR (k.scope='ENGAGEMENT' AND k.engagement_id=?))"; params.append(engagement_id)
            elif scope.upper() != "ENGAGEMENT":
                sql += " AND k.scope='GENERAL'"
            sql += " ORDER BY " + best + "CASE k.status WHEN 'APPROVED' THEN 0 WHEN 'PENDING' THEN 1 ELSE 2 END, k.updated_at DESC LIMIT ?"
            params.append(max(1,min(int(limit),500)))
            return [self._record(r) for r in db.execute(sql,params).fetchall()]

    def update(self, record_id: str, changes: dict[str, Any], change_note: str = "updated", by: str = "") -> dict[str, Any] | None:
        """Change a record. Who wrote it first stays; ``by`` is kept as the last one to change its words, and a note changed after its approval waits for another."""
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
            if any(new[k] != old[k] for k in allowed - {"status"}):
                new["edited_by"] = by
                if old["status"] == "APPROVED" and "status" not in changes: new["status"] = "PENDING"
            if not new["title"].strip() or not new["content"].strip(): raise ValueError("title and content are required")
            if new["scope"]=="ENGAGEMENT" and not new.get("engagement_id"): raise ValueError("engagement_id is required for engagement-scoped knowledge")
            version=old["version"]+1; now=_now(); prov=json.dumps(new["provenance"],sort_keys=True)
            db.execute("""UPDATE knowledge_records SET title=?,content=?,category=?,status=?,scope=?,engagement_id=?,provenance=?,updated_at=?,version=?,edited_by=? WHERE id=?""",
                       (new["title"],new["content"],new["category"],new["status"],new["scope"],new.get("engagement_id"),prov,now,version,new["edited_by"],record_id))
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
