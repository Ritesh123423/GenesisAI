"""What this running server was built from, so a stale process cannot pass for the current code.

Python reads its modules once, when the process starts. A server left running while the code changes keeps serving the
old behaviour (for example the old answer "not available in this chat yet" to a workpaper request) with nothing to show
it. The health endpoint reports when the process started, which source files changed afterwards, and which delivery
features this process has loaded.
"""

from __future__ import annotations

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

STARTED = time.time()
_PACKAGE = Path(__file__).resolve().parents[1]
_cache: dict[str, Any] = {"at": None, "changed": []}


def _changed_since_start() -> list[str]:
    now = time.monotonic()
    if _cache["at"] is not None and now - _cache["at"] < 5:  # a directory walk on every health poll is not needed
        return _cache["changed"]
    changed = []
    for path in _PACKAGE.rglob("*.py"):
        try:
            if path.stat().st_mtime > STARTED + 1:
                changed.append(str(path.relative_to(_PACKAGE.parent)))
        except OSError:
            continue
    _cache.update(at=now, changed=sorted(changed))
    return _cache["changed"]


def build_info(platform: Any) -> dict[str, Any]:
    changed = _changed_since_start()
    return {
        "started_at": datetime.fromtimestamp(STARTED, tz=timezone.utc).isoformat(),
        "code_changed_since_start": bool(changed),
        "changed_files": changed[:10],
        "features": {
            "artifact_delivery": getattr(platform, "artifacts", None) is not None,
            "data_engines": getattr(platform, "datasets", None) is not None,
            "document_api": getattr(platform, "documents", None) is not None,
        },
        "notice": ("The code changed after this server started, so it is still running the old version. "
                   "Restart the server to use the current code." if changed else None),
    }
