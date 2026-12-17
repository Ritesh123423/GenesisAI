"""Password hashing, session management, and RBAC / tenant-isolation helpers."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from audit_agent.platform.db import PlatformDB

ROLES = {"ADMIN", "AUDITOR", "CLIENT"}


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password using PBKDF2-HMAC-SHA256 (200,000 iterations) with a 16-byte random salt."""
    if not password or len(password) < 6:
        raise ValueError("Password must be at least 6 characters")
    raw_salt = salt or secrets.token_bytes(16)
    derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, 200_000, dklen=32)
    return f"pbkdf2_sha256${raw_salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Verify a plaintext password against a stored PBKDF2-HMAC-SHA256 hash."""
    try:
        scheme, salt_hex, digest_hex = stored_hash.split("$", 2)
        if scheme != "pbkdf2_sha256":
            return False
        raw_salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        derived = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), raw_salt, 200_000, dklen=32)
        return hmac.compare_digest(derived, expected)
    except Exception:
        return False


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AuthService:
    """Handles user login, session tokens, RBAC, and organisation/engagement isolation."""

    def __init__(self, db: PlatformDB, session_ttl_hours: int = 24) -> None:
        self.db = db
        self.session_ttl_hours = session_ttl_hours

    def seed_default_users_and_orgs(self) -> None:
        """Seed initial organisations, users, and sample engagements if the DB is empty."""
        with self.db.connect() as conn:
            count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
            if count > 0:
                return

        now = self.db.now()
        org_acme = self.db.create_organisation("Acme Manufacturing Ltd.", "Manufacturing")
        org_globex = self.db.create_organisation("Globex Retail Corp.", "Retail")

        admin = self.create_user("admin@genesisai.local", "System Administrator", "ADMIN", None, "Admin@1234")
        auditor = self.create_user("auditor@genesisai.local", "Senior Lead Auditor", "AUDITOR", None, "Auditor@1234")
        self.create_user("client.acme@acme.local", "Acme Finance Controller", "CLIENT", org_acme["id"], "Client@1234")
        self.create_user("client.globex@globex.local", "Globex CFO", "CLIENT", org_globex["id"], "Client@1234")

        eng1 = self.db.create_engagement(
            org_id=org_acme["id"],
            name="FY2026 Cash & Bank Reconciliation Audit",
            reporting_period="FY 2026 Q3",
            audit_areas=["Cash & Bank", "Accounts Payable", "Revenue Cut-off"],
            deadline="2026-12-15",
            created_by=auditor["id"],
        )
        self.db.assign_engagement_member(eng1["id"], auditor["id"], "Lead Auditor")
        self.db.assign_engagement_member(eng1["id"], admin["id"], "Reviewer")
        self.db.create_document_request(
            engagement_id=eng1["id"],
            title="Bank Book & Bank Statement (Q3)",
            description="Upload Q3 Bank Book (.xlsx) and official Bank Statement (.xlsx or .pdf).",
            audit_area="Cash & Bank",
            due_date="2026-12-05",
            requested_by=auditor["id"],
        )
        self.db.create_task(
            engagement_id=eng1["id"],
            title="Perform 3-pass Bank vs Book Reconciliation",
            audit_area="Cash & Bank",
            assigned_to=auditor["id"],
            due_date="2026-12-10",
        )

        eng2 = self.db.create_engagement(
            org_id=org_globex["id"],
            name="FY2026 Inventory & AP Review",
            reporting_period="FY 2026 Q3",
            audit_areas=["Accounts Payable", "Inventory"],
            deadline="2026-12-20",
            created_by=auditor["id"],
        )
        self.db.assign_engagement_member(eng2["id"], auditor["id"], "Lead Auditor")
        self.db.log_event(
            actor_id=admin["id"],
            actor_role="ADMIN",
            org_id=None,
            engagement_id=None,
            action="platform_initialized",
            target_type="system",
            target_id="genesisai",
            details={"seeded_at": now},
            is_client_visible=False,
        )

    def create_user(
        self,
        email: str,
        full_name: str,
        role: str,
        org_id: str | None,
        password: str,
    ) -> dict[str, Any]:
        role_u = role.upper()
        if role_u not in ROLES:
            raise ValueError(f"Invalid role: {role}")
        if role_u == "CLIENT" and not org_id:
            raise ValueError("CLIENT users must belong to an organisation")
        pw_hash = hash_password(password)
        return self.db.create_user(email=email.strip().lower(), full_name=full_name.strip(), role=role_u, org_id=org_id, password_hash=pw_hash)

    def login(self, email: str, password: str) -> dict[str, Any] | None:
        user = self.db.get_user_by_email(email.strip().lower())
        if not user or not user["is_active"]:
            return None
        if not verify_password(password, user["password_hash"]):
            return None

        raw_token = secrets.token_urlsafe(32)
        expires = (datetime.now(tz=timezone.utc) + timedelta(hours=self.session_ttl_hours)).isoformat()
        self.db.create_auth_session(_hash_token(raw_token), user["id"], expires)
        safe_user = {k: v for k, v in user.items() if k != "password_hash"}
        self.db.log_event(
            actor_id=user["id"],
            actor_role=user["role"],
            org_id=user["org_id"],
            engagement_id=None,
            action="user_login",
            target_type="user",
            target_id=user["id"],
            details={"email": user["email"]},
            is_client_visible=False,
        )
        return {"token": raw_token, "expires_at": expires, "user": safe_user}

    def authenticate(self, token: str | None) -> dict[str, Any] | None:
        if not token:
            return None
        sess = self.db.get_auth_session(_hash_token(token))
        if not sess:
            return None
        if sess["expires_at"] < datetime.now(tz=timezone.utc).isoformat():
            self.db.delete_auth_session(_hash_token(token))
            return None
        user = self.db.get_user_by_id(sess["user_id"])
        if not user or not user["is_active"]:
            return None
        return {k: v for k, v in user.items() if k != "password_hash"}

    def logout(self, token: str | None) -> None:
        if token:
            self.db.delete_auth_session(_hash_token(token))

    def can_access_engagement(self, user: dict[str, Any], engagement_id: str) -> bool:
        eng = self.db.get_engagement(engagement_id)
        if not eng:
            return False
        role = user["role"]
        if role == "ADMIN":
            return True
        if role == "CLIENT":
            return bool(user.get("org_id") and user["org_id"] == eng["org_id"])
        if role == "AUDITOR":
            # Assigned auditors or engagement creator
            if eng.get("created_by") == user["id"]:
                return True
            return self.db.is_engagement_member(engagement_id, user["id"])
        return False
