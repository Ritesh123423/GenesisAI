"""Persistent chat session storage for GenesisAI."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class ChatSessionStore:
    """Saves and loads full chat sessions (messages + UI events) as JSON files."""

    def __init__(self, sessions_dir: str | Path = "./audit_output/conversations") -> None:
        self.sessions_dir = Path(sessions_dir).expanduser().resolve()
        self.sessions_dir.mkdir(parents=True, exist_ok=True)

    def _path(self, session_id: str) -> Path:
        safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
        return self.sessions_dir / f"{safe}.json"

    def create_session(self, title: str = "New Audit Chat") -> dict[str, Any]:
        sid = datetime.now(tz=timezone.utc).strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
        session = {
            "id": sid,
            "title": title,
            "created_utc": datetime.now(tz=timezone.utc).isoformat(),
            "updated_utc": datetime.now(tz=timezone.utc).isoformat(),
            "ui_events": [],
            "llm_messages": [],
        }
        self.save_session(session)
        return session

    def list_sessions(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for p in self.sessions_dir.glob("*.json"):
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                items.append({
                    "id": data["id"],
                    "title": data.get("title", "Audit Chat"),
                    "updated_utc": data.get("updated_utc", ""),
                    "message_count": len(data.get("ui_events", [])),
                })
            except Exception:
                continue
        items.sort(key=lambda x: x.get("updated_utc", ""), reverse=True)
        return items

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        p = self._path(session_id)
        if not p.exists():
            return None
        return json.loads(p.read_text(encoding="utf-8"))

    def save_session(self, session: dict[str, Any]) -> None:
        session["updated_utc"] = datetime.now(tz=timezone.utc).isoformat()
        self._path(session["id"]).write_text(json.dumps(session, indent=2, default=str), encoding="utf-8")

    def delete_session(self, session_id: str) -> bool:
        p = self._path(session_id)
        if p.exists():
            p.unlink()
            return True
        return False
