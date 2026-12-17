"""Immutable JSONL audit trail logger for agent actions and tool executions."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class AuditTrailLogger:
    """Appends every agent reasoning step and tool execution to a JSONL log."""

    def __init__(self, log_path: str | Path = "./audit_output/audit_trail.jsonl") -> None:
        self.log_path = Path(log_path).expanduser().resolve()
        self.log_path.parent.mkdir(parents=True, exist_ok=True)

    def log(self, event_type: str, payload: dict[str, Any]) -> None:
        entry = {
            "timestamp_utc": datetime.now(tz=timezone.utc).isoformat(),
            "event_type": event_type,
            **payload,
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, default=str) + "\n")
