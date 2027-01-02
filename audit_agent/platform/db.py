"""SQLite persistence layer for the GenesisAI Enterprise Audit Platform."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class PlatformDB:
    """Thread-safe SQLite store for organisations, users, engagements, evidence, exceptions, and workpapers."""

    def __init__(self, db_path: str | Path = "./audit_output/platform.sqlite3") -> None:
        self.db_path = Path(db_path).expanduser().resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @staticmethod
    def now() -> str:
        return datetime.now(tz=timezone.utc).isoformat()

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_schema(self) -> None:
        with self.connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS organisations (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE,
                    industry TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS users (
                    id TEXT PRIMARY KEY,
                    email TEXT NOT NULL UNIQUE,
                    full_name TEXT NOT NULL,
                    role TEXT NOT NULL,
                    org_id TEXT REFERENCES organisations(id) ON DELETE SET NULL,
                    password_hash TEXT NOT NULL,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS engagements (
                    id TEXT PRIMARY KEY,
                    org_id TEXT NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    reporting_period TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'PLANNING',
                    audit_areas_json TEXT NOT NULL DEFAULT '[]',
                    deadline TEXT NOT NULL DEFAULT '',
                    created_by TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS engagement_members (
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    role_in_engagement TEXT NOT NULL DEFAULT 'Auditor',
                    assigned_at TEXT NOT NULL,
                    PRIMARY KEY (engagement_id, user_id)
                );
                CREATE TABLE IF NOT EXISTS audit_tasks (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    audit_area TEXT NOT NULL DEFAULT 'General',
                    assigned_to TEXT REFERENCES users(id),
                    due_date TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'PENDING',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS document_requests (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    title TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    audit_area TEXT NOT NULL DEFAULT 'General',
                    due_date TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'REQUESTED',
                    requested_by TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS clarifications (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    request_id TEXT REFERENCES document_requests(id) ON DELETE SET NULL,
                    author_id TEXT NOT NULL REFERENCES users(id),
                    author_name TEXT NOT NULL,
                    author_role TEXT NOT NULL,
                    message TEXT NOT NULL,
                    is_internal INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS evidence_items (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    org_id TEXT NOT NULL REFERENCES organisations(id) ON DELETE CASCADE,
                    original_filename TEXT NOT NULL,
                    stored_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    extension TEXT NOT NULL,
                    category TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,
                    duplicate_of TEXT,
                    processing_status TEXT NOT NULL DEFAULT 'PARSED',
                    validation_error TEXT NOT NULL DEFAULT '',
                    metadata_json TEXT NOT NULL DEFAULT '{}',
                    uploaded_by TEXT REFERENCES users(id),
                    uploaded_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS reconciliation_runs (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    left_evidence_id TEXT NOT NULL REFERENCES evidence_items(id),
                    right_evidence_id TEXT NOT NULL REFERENCES evidence_items(id),
                    mapping_json TEXT NOT NULL,
                    rules_json TEXT NOT NULL DEFAULT '{}',
                    summary_json TEXT NOT NULL,
                    result_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'COMPLETED',
                    created_by TEXT REFERENCES users(id),
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exceptions (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    run_id TEXT REFERENCES reconciliation_runs(id) ON DELETE SET NULL,
                    category TEXT NOT NULL,
                    source_ref TEXT NOT NULL DEFAULT '',
                    source_file TEXT NOT NULL DEFAULT '',
                    amount REAL,
                    txn_date TEXT NOT NULL DEFAULT '',
                    description TEXT NOT NULL,
                    severity TEXT NOT NULL DEFAULT 'MEDIUM',
                    suggested_resolution TEXT NOT NULL DEFAULT '',
                    auditor_decision TEXT NOT NULL DEFAULT '',
                    reviewer_comments TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'OPEN',
                    history_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS workpapers (
                    id TEXT PRIMARY KEY,
                    engagement_id TEXT NOT NULL REFERENCES engagements(id) ON DELETE CASCADE,
                    wp_ref TEXT NOT NULL,
                    audit_area TEXT NOT NULL,
                    reporting_period TEXT NOT NULL,
                    objective TEXT NOT NULL DEFAULT '',
                    procedure_performed TEXT NOT NULL DEFAULT '',
                    evidence_ids_json TEXT NOT NULL DEFAULT '[]',
                    results_json TEXT NOT NULL DEFAULT '{}',
                    exception_ids_json TEXT NOT NULL DEFAULT '[]',
                    conclusion TEXT NOT NULL DEFAULT '',
                    prepared_by TEXT REFERENCES users(id),
                    reviewed_by TEXT REFERENCES users(id),
                    approval_status TEXT NOT NULL DEFAULT 'DRAFT',
                    version INTEGER NOT NULL DEFAULT 1,
                    history_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS system_audit_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    actor_id TEXT,
                    actor_role TEXT,
                    org_id TEXT,
                    engagement_id TEXT,
                    action TEXT NOT NULL,
                    target_type TEXT NOT NULL DEFAULT '',
                    target_id TEXT NOT NULL DEFAULT '',
                    details_json TEXT NOT NULL DEFAULT '{}',
                    is_client_visible INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                """
            )
            there = {row["name"] for row in db.execute("PRAGMA table_info(engagements)")}
            for column in ("jurisdiction", "framework"):       # blank: India and Ind AS, see genesis/knowledge
                if column not in there:
                    db.execute(f"ALTER TABLE engagements ADD COLUMN {column} TEXT NOT NULL DEFAULT ''")

    # --- Organisations ---
    def create_organisation(self, name: str, industry: str = "") -> dict[str, Any]:
        oid = uuid.uuid4().hex[:12]
        now = self.now()
        with self.connect() as db:
            db.execute("INSERT INTO organisations(id, name, industry, created_at) VALUES (?,?,?,?)", (oid, name.strip(), industry.strip(), now))
            return dict(db.execute("SELECT * FROM organisations WHERE id=?", (oid,)).fetchone())

    def list_organisations(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM organisations ORDER BY name").fetchall()]

    # --- Users & Sessions ---
    def create_user(self, *, email: str, full_name: str, role: str, org_id: str | None, password_hash: str) -> dict[str, Any]:
        uid = uuid.uuid4().hex[:12]
        now = self.now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO users(id, email, full_name, role, org_id, password_hash, is_active, created_at) VALUES (?,?,?,?,?,?,1,?)",
                (uid, email, full_name, role, org_id, password_hash, now),
            )
            return dict(db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())

    def get_user_by_email(self, email: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
            return dict(row) if row else None

    def get_user_by_id(self, user_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
            return dict(row) if row else None

    def list_users(self) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                "SELECT u.id, u.email, u.full_name, u.role, u.org_id, o.name AS org_name, u.is_active, u.created_at "
                "FROM users u LEFT JOIN organisations o ON o.id=u.org_id ORDER BY u.created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    def update_user_status(self, user_id: str, is_active: bool) -> dict[str, Any] | None:
        with self.connect() as db:
            db.execute("UPDATE users SET is_active=? WHERE id=?", (1 if is_active else 0, user_id))
            row = db.execute("SELECT id, email, full_name, role, org_id, is_active, created_at FROM users WHERE id=?", (user_id,)).fetchone()
            return dict(row) if row else None

    def create_auth_session(self, token_hash: str, user_id: str, expires_at: str) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO auth_sessions(token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
                (token_hash, user_id, self.now(), expires_at),
            )

    def get_auth_session(self, token_hash: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute("SELECT * FROM auth_sessions WHERE token_hash=?", (token_hash,)).fetchone()
            return dict(row) if row else None

    def delete_auth_session(self, token_hash: str) -> None:
        with self.connect() as db:
            db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (token_hash,))

    # --- Engagements & Members ---
    def create_engagement(
        self,
        *,
        org_id: str,
        name: str,
        reporting_period: str,
        audit_areas: list[str] | None = None,
        deadline: str = "",
        created_by: str | None = None,
        status: str = "PLANNING",
        jurisdiction: str = "",
        framework: str = "",
    ) -> dict[str, Any]:
        eid = uuid.uuid4().hex[:12]
        now = self.now()
        with self.connect() as db:
            db.execute(
                "INSERT INTO engagements(id, org_id, name, reporting_period, status, audit_areas_json, deadline, created_by, created_at, updated_at, jurisdiction, framework) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (eid, org_id, name.strip(), reporting_period.strip(), status.upper(), json.dumps(audit_areas or []), deadline, created_by, now, now, jurisdiction.strip(), framework.strip()),
            )
        return self.get_engagement(eid)  # type: ignore[return-value]

    def get_engagement(self, engagement_id: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT e.*, o.name AS org_name FROM engagements e JOIN organisations o ON o.id=e.org_id WHERE e.id=?",
                (engagement_id,),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            d["audit_areas"] = json.loads(d.pop("audit_areas_json", "[]"))
            return d

    def list_engagements_for_user(self, user: dict[str, Any]) -> list[dict[str, Any]]:
        role = user["role"]
        with self.connect() as db:
            if role == "ADMIN":
                rows = db.execute(
                    "SELECT e.*, o.name AS org_name FROM engagements e JOIN organisations o ON o.id=e.org_id ORDER BY e.updated_at DESC"
                ).fetchall()
            elif role == "CLIENT":
                rows = db.execute(
                    "SELECT e.*, o.name AS org_name FROM engagements e JOIN organisations o ON o.id=e.org_id "
                    "WHERE e.org_id=? ORDER BY e.updated_at DESC",
                    (user.get("org_id") or "",),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT DISTINCT e.*, o.name AS org_name FROM engagements e "
                    "JOIN organisations o ON o.id=e.org_id "
                    "LEFT JOIN engagement_members m ON m.engagement_id=e.id "
                    "WHERE e.created_by=? OR m.user_id=? ORDER BY e.updated_at DESC",
                    (user["id"], user["id"]),
                ).fetchall()
            result = []
            for r in rows:
                d = dict(r)
                d["audit_areas"] = json.loads(d.pop("audit_areas_json", "[]"))
                result.append(d)
            return result

    def assign_engagement_member(self, engagement_id: str, user_id: str, role_in_engagement: str = "Auditor") -> None:
        with self.connect() as db:
            db.execute(
                "INSERT OR REPLACE INTO engagement_members(engagement_id, user_id, role_in_engagement, assigned_at) VALUES (?,?,?,?)",
                (engagement_id, user_id, role_in_engagement, self.now()),
            )

    def is_engagement_member(self, engagement_id: str, user_id: str) -> bool:
        with self.connect() as db:
            row = db.execute(
                "SELECT 1 FROM engagement_members WHERE engagement_id=? AND user_id=?",
                (engagement_id, user_id),
            ).fetchone()
            return row is not None

    # --- Tasks, Document Requests & Clarifications ---
    def create_task(self, *, engagement_id: str, title: str, audit_area: str = "General", assigned_to: str | None = None, due_date: str = "") -> dict[str, Any]:
        tid = uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute(
                "INSERT INTO audit_tasks(id, engagement_id, title, audit_area, assigned_to, due_date, status, created_at) VALUES (?,?,?,?,?,?,?,?)",
                (tid, engagement_id, title.strip(), audit_area, assigned_to, due_date, "PENDING", self.now()),
            )
            return dict(db.execute("SELECT * FROM audit_tasks WHERE id=?", (tid,)).fetchone())

    def list_tasks(self, engagement_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM audit_tasks WHERE engagement_id=? ORDER BY created_at DESC", (engagement_id,)).fetchall()]

    def create_document_request(self, *, engagement_id: str, title: str, description: str = "", audit_area: str = "General", due_date: str = "", requested_by: str | None = None) -> dict[str, Any]:
        rid = uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute(
                "INSERT INTO document_requests(id, engagement_id, title, description, audit_area, due_date, status, requested_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (rid, engagement_id, title.strip(), description.strip(), audit_area, due_date, "REQUESTED", requested_by, self.now()),
            )
            return dict(db.execute("SELECT * FROM document_requests WHERE id=?", (rid,)).fetchone())

    def list_document_requests(self, engagement_id: str) -> list[dict[str, Any]]:
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT * FROM document_requests WHERE engagement_id=? ORDER BY created_at DESC", (engagement_id,)).fetchall()]

    def update_document_request_status(self, request_id: str, status: str) -> None:
        with self.connect() as db:
            db.execute("UPDATE document_requests SET status=? WHERE id=?", (status.upper(), request_id))

    def add_clarification(self, *, engagement_id: str, request_id: str | None, author_id: str, author_name: str, author_role: str, message: str, is_internal: bool = False) -> dict[str, Any]:
        cid = uuid.uuid4().hex[:12]
        with self.connect() as db:
            db.execute(
                "INSERT INTO clarifications(id, engagement_id, request_id, author_id, author_name, author_role, message, is_internal, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (cid, engagement_id, request_id, author_id, author_name, author_role, message.strip(), 1 if is_internal else 0, self.now()),
            )
            return dict(db.execute("SELECT * FROM clarifications WHERE id=?", (cid,)).fetchone())

    def list_clarifications(self, engagement_id: str, include_internal: bool = False) -> list[dict[str, Any]]:
        with self.connect() as db:
            sql = "SELECT * FROM clarifications WHERE engagement_id=?"
            if not include_internal:
                sql += " AND is_internal=0"
            sql += " ORDER BY created_at ASC"
            return [dict(r) for r in db.execute(sql, (engagement_id,)).fetchall()]

    # --- Audit Trail ---
    def log_event(
        self,
        *,
        actor_id: str | None,
        actor_role: str | None,
        org_id: str | None,
        engagement_id: str | None,
        action: str,
        target_type: str = "",
        target_id: str = "",
        details: dict[str, Any] | None = None,
        is_client_visible: bool = False,
    ) -> None:
        with self.connect() as db:
            db.execute(
                "INSERT INTO system_audit_logs(actor_id, actor_role, org_id, engagement_id, action, target_type, target_id, details_json, is_client_visible, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?)",
                (actor_id, actor_role, org_id, engagement_id, action, target_type, target_id, json.dumps(details or {}, default=str), 1 if is_client_visible else 0, self.now()),
            )

    def list_audit_logs(self, *, engagement_id: str | None = None, client_only: bool = False, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as db:
            sql = "SELECT * FROM system_audit_logs WHERE 1=1"
            params: list[Any] = []
            if engagement_id:
                sql += " AND engagement_id=?"
                params.append(engagement_id)
            if client_only:
                sql += " AND is_client_visible=1"
            sql += " ORDER BY id DESC LIMIT ?"
            params.append(limit)
            rows = []
            for r in db.execute(sql, params).fetchall():
                d = dict(r)
                d["details"] = json.loads(d.pop("details_json", "{}"))
                rows.append(d)
            return rows
