"""Local model settings and the single authoritative health report.

Two things live here:

* **Settings** – what an administrator saved, what is active now, and why they
  differ. Precedence is the same at startup and after a save: an explicit
  command-line value, then the saved setting, then the built-in default.
* **Health** – reachable, installed, loaded and inference are separate facts.
  ``True``/``False`` are observations; ``None`` means unknown. Inference is only
  ever tested when someone asks for it, and nothing here loads a model on its own.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable

from audit_agent.agent.ollama_client import OllamaClient, OllamaError, set_runtime_options
from audit_agent.genesis import gateway
from audit_agent.genesis.gateway import DEFAULT_BASE_URL, DEFAULT_MODEL

DEFAULTS: dict[str, Any] = {"num_ctx": gateway.MAX_CONTEXT, "timeout": 120, "keep_alive": gateway.KEEP_ALIVE, "max_steps": 12}
INTEGER_LIMITS = {"num_ctx": (512, gateway.MAX_CONTEXT), "timeout": (5, 600), "max_steps": (1, 30)}
SETTING_KEYS = ("model", "base_url", "num_ctx", "timeout", "keep_alive", "max_steps")
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}

# A successful test stops counting towards readiness after this long.
INFERENCE_FRESH_SECONDS = 5 * 60

_TEST_PROMPT = [{"role": "user", "content": "Reply with the single word OK."}]
_TEST_MESSAGES = {
    "unavailable": "Could not connect to the Ollama service.",
    "model_unavailable": "The configured model is not installed in Ollama.",
    "timeout": "The model did not answer within the request timeout.",
    "not_permitted": "The model was not loaded: it is too large for this Mac, or too little memory is free right now.",
    "inference_failed": "Ollama accepted the connection but the model did not return a usable answer.",
}


class InferenceTestBusy(RuntimeError):
    """Raised when a test is requested while another one is running."""


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat()


def validate_setting(key: str, value: Any) -> Any:
    """Return the cleaned value, or raise ``ValueError`` with a usable message."""
    if key in INTEGER_LIMITS:
        low, high = INTEGER_LIMITS[key]
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a whole number.")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a whole number.")
        if not low <= number <= high:
            raise ValueError(f"{key} must be between {low} and {high}.")
        return number
    text = str(value or "").strip()
    if key == "model":
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", text):
            raise ValueError("model is not a valid Ollama model name.")
        if gateway.too_large(text):
            raise ValueError(gateway.refusal(text))
        return text
    if key == "keep_alive":
        if not re.fullmatch(r"-?\d{1,6}(ms|s|m|h)?", text):
            raise ValueError("keep_alive must look like 5m or 30s.")
        if not 0 <= gateway.seconds_of(text) <= gateway.KEEP_ALIVE_SECONDS:
            raise ValueError("keep_alive can be at most 5m, so that the model does not stay in the Mac's memory.")
        return text
    if key == "base_url":
        parts = urllib.parse.urlsplit(text)
        try:
            parts.port  # raises on a malformed port
        except ValueError:
            raise ValueError("base_url has an invalid port.")
        if (parts.scheme not in {"http", "https"} or parts.hostname not in LOOPBACK_HOSTS
                or parts.username or parts.password or parts.query or parts.fragment
                or parts.path not in {"", "/"}):
            raise ValueError("base_url must be a local address such as http://127.0.0.1:11434. "
                             "Audit data is not sent to remote model servers.")
        return text.rstrip("/")
    raise ValueError(f"Unknown model setting: {key}")


class ModelRuntime:
    """Saved settings, active settings and the last explicit inference test."""

    def __init__(self, config_path: str | Path, cli_model: str | None = None,
                 cli_base_url: str | None = None) -> None:
        self.config_path = Path(config_path)
        self.overrides = {key: value for key, value in
                          (("model", cli_model), ("base_url", cli_base_url)) if value}
        self.policy_path = self.config_path.with_name("model_policy.json")
        self.names: Callable[[str], Iterable[str]] | None = None      # the names in the files of an engagement, set by the platform that keeps them
        self._write_lock = threading.Lock()
        self._test_lock = threading.Lock()
        self._last_test: dict[str, Any] | None = None
        self._last_success_at: str | None = None
        self._tested_target: tuple[str, str] | None = None
        self.load_error: str | None = None
        self.saved = self._load()

    # ------------------------------------------------------------ settings

    def _load(self) -> dict[str, Any]:
        self.load_error = None
        if not self.config_path.exists():
            return {}
        try:
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("not a JSON object")
        except (OSError, ValueError):
            self.load_error = "The saved model settings could not be read, so defaults are active."
            return {}
        saved: dict[str, Any] = {}
        rejected: list[str] = []
        for key in SETTING_KEYS:
            if key not in raw or raw[key] in (None, ""):
                continue
            try:
                saved[key] = validate_setting(key, raw[key])
            except ValueError as exc:
                rejected.append(str(exc))
        if rejected:
            self.load_error = "Some saved settings are not applied: " + " ".join(rejected)
        return saved

    def _resolve(self) -> tuple[dict[str, Any], dict[str, str]]:
        environment_url = os.environ.get("OLLAMA_HOST")
        defaults = {"model": DEFAULT_MODEL, "base_url": environment_url or DEFAULT_BASE_URL, **DEFAULTS}
        active: dict[str, Any] = {}
        sources: dict[str, str] = {}
        for key in SETTING_KEYS:
            if key in self.overrides:
                active[key], sources[key] = self.overrides[key], "command line"
            elif key in self.saved:
                active[key], sources[key] = self.saved[key], "saved"
            else:
                active[key] = defaults[key]
                sources[key] = "environment" if key == "base_url" and environment_url else "default"
        active["base_url"] = str(active["base_url"]).rstrip("/")
        return active, sources

    @property
    def active(self) -> dict[str, Any]:
        return self._resolve()[0]

    def settings(self) -> dict[str, Any]:
        """Saved and active settings, side by side."""
        active, sources = self._resolve()
        differences = [
            {"key": key, "saved": value, "active": active[key], "reason": f"overridden by the {sources[key]}"}
            for key, value in self.saved.items() if value != active[key]
        ]
        return {
            # Top-level values are what the settings form shows: saved, else active.
            **{key: self.saved.get(key, active[key]) for key in SETTING_KEYS},
            "saved": dict(self.saved), "active": active, "sources": sources,
            "differences": differences, "load_error": self.load_error,
        }

    def save(self, changes: dict[str, Any]) -> None:
        """Validate every supplied value, then persist them together."""
        cleaned = {key: validate_setting(key, changes[key]) for key in SETTING_KEYS
                   if key in changes and changes[key] not in (None, "")}
        with self._write_lock:
            merged = {**self.saved, **cleaned}
            self.config_path.parent.mkdir(parents=True, exist_ok=True)
            temporary = self.config_path.with_name(self.config_path.name + ".tmp")
            temporary.write_text(json.dumps(merged, indent=2), encoding="utf-8")
            os.replace(temporary, self.config_path)
            self.saved = merged
            self.load_error = None

    def apply(self, state: Any) -> None:
        """Push the active settings into every running model consumer."""
        active = self.active
        set_runtime_options(timeout=active["timeout"], num_ctx=active["num_ctx"],
                            keep_alive=active["keep_alive"])
        gateway.configure(model=active["model"], base_url=active["base_url"], policy=self.policy_path, names=self.names)
        if state is None:
            return
        state.model = active["model"]
        state.base_url = active["base_url"]
        agent = getattr(state, "agent", None)
        if agent is not None:
            agent.max_steps = active["max_steps"]
            client = getattr(agent, "client", None)
            if client is not None:
                client.model = active["model"]
                client.base_url = active["base_url"]
                client.timeout_seconds = active["timeout"]
                client.num_ctx = active["num_ctx"]
                client.keep_alive = active["keep_alive"]
        assistant = getattr(state, "engagement_assistant", None)
        if assistant is not None:
            assistant.model = active["model"]
            assistant.base_url = active["base_url"]

    # -------------------------------------------------------------- health

    def _client(self) -> OllamaClient:
        active = self.active
        return OllamaClient(model=active["model"], base_url=active["base_url"],
                            timeout_seconds=active["timeout"], num_ctx=active["num_ctx"],
                            keep_alive=active["keep_alive"])

    def run_inference_test(self) -> dict[str, Any]:
        """Send one small real request to the configured model and record the outcome."""
        if not self._test_lock.acquire(blocking=False):
            raise InferenceTestBusy("An inference test is already running.")
        try:
            client = self._client()
            started = time.monotonic()
            category = "ok"
            status = client.check_health()
            if not status.get("running"):
                category = "unavailable"
            elif not status.get("model_available"):
                category = "model_unavailable"
            else:
                try:
                    reply = client.chat(_TEST_PROMPT, temperature=0.0, max_tokens=8, confidential=True)      # it is the local model that is tested
                    if not str(reply["message"].get("content") or "").strip():
                        category = "inference_failed"
                except OllamaError as exc:
                    category = exc.category if exc.category in _TEST_MESSAGES else "inference_failed"
            ok = category == "ok"
            result = {
                "ok": ok,
                "category": category,
                "error": None if ok else _TEST_MESSAGES[category],
                "checked_at": _now(),
                "duration_ms": int((time.monotonic() - started) * 1000),
            }
            target = (client.model, client.base_url)
            if target != self._tested_target:
                self._last_success_at = None
            self._tested_target = target
            self._last_test = result
            if ok:
                self._last_success_at = result["checked_at"]
            return dict(result)
        finally:
            self._test_lock.release()

    def health(self) -> dict[str, Any]:
        """Observe the service now. Never sends an inference request."""
        client = self._client()
        status = client.check_health()
        reachable = bool(status.get("running"))
        installed = bool(status.get("model_available")) if reachable else None
        loaded: bool | None = None
        loaded_error = None
        if reachable:
            probe = client.check_loaded()
            loaded, loaded_error = probe["loaded"], probe["error"]

        # A result for a different model or server says nothing about this one.
        current = self._tested_target == (client.model, client.base_url)
        test = self._last_test if current else None
        if test is None:
            inference = {"status": "not_tested", "ok": None, "category": None, "error": None, "checked_at": None}
        else:
            age = (datetime.now(tz=timezone.utc) - datetime.fromisoformat(test["checked_at"])).total_seconds()
            state = "stale" if age > INFERENCE_FRESH_SECONDS else ("succeeded" if test["ok"] else "failed")
            inference = {"status": state, **test}
        successful = {"succeeded": True, "failed": False}.get(inference["status"])

        checked_at = _now()
        if not reachable:
            readiness = "unreachable"
            last_error = {"category": "unavailable", "message": status.get("error") or _TEST_MESSAGES["unavailable"],
                          "at": checked_at}
        else:
            if not installed:
                readiness = "model_missing"
            elif successful is False:
                readiness = "inference_failed"
            elif successful:
                readiness = "ready"
            elif inference["status"] == "stale":
                readiness = "inference_stale"
            else:
                readiness = "inference_not_tested"
            if inference["status"] == "failed":
                last_error = {"category": inference["category"], "message": inference["error"],
                              "at": inference["checked_at"]}
            elif loaded_error:
                last_error = {"category": "loaded_unknown", "message": loaded_error, "at": checked_at}
            else:
                last_error = None

        report = {
            # Original keys, kept for existing callers.
            "running": reachable,
            "base_url": client.base_url,
            "configured_model": client.model,
            "model_available": bool(installed),
            "models": status.get("models", []),
            # The contract.
            "reachable": reachable,
            "installed": installed,
            "loaded": loaded,
            "inference": inference,
            "inference_successful": successful,
            "last_successful_inference_at": self._last_success_at if current else None,
            "last_error": last_error,
            "readiness": readiness,
            "inference_fresh_seconds": INFERENCE_FRESH_SECONDS,
            "checked_at": checked_at,
        }
        if not reachable:
            report["error"] = status.get("error") or _TEST_MESSAGES["unavailable"]
        return report
