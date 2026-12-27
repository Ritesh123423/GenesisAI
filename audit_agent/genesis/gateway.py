"""Provider-neutral model gateway.

* Local inference (Ollama) is the baseline and needs no permission.
* External providers (Gemini, Grok, any OpenAI-compatible endpoint) are off by default. One is used only when
  all of these hold: it is enabled in the policy file, its API key is in the environment, the zero-spend guard
  allows it, and — when the request carries client evidence — the engagement has been approved for it.
* Each call is timed, retried on transient faults, validated when structured output is asked for, and recorded
  in a usage log (no prompt text is logged, only sizes, model, latency and outcome).
* When no reasoning engine is reachable the gateway says so plainly; callers fall back to deterministic work
  and must not claim AI execution.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

# Roles a task can ask for. The router picks the installed model that suits the role best.
ROLES = ("chat", "reason", "code", "extract")


class GatewayError(RuntimeError):
    """A model call could not be made or did not return a usable answer."""


class NotPermitted(GatewayError):
    """The policy forbids this call (zero-spend guard, privacy, or provider disabled)."""


def _now() -> str:
    return datetime.now(tz=timezone.utc).isoformat(timespec="seconds")


# --------------------------------------------------------------------------------------------------- policy
@dataclass
class Policy:
    """What the user allows. Stored as JSON beside the workspace data; defaults are the safe ones."""

    external_enabled: dict[str, bool] = field(default_factory=dict)   # provider -> enabled by the user
    free_tier_confirmed: dict[str, bool] = field(default_factory=dict)  # provider -> user confirmed it costs nothing
    approved_engagements: dict[str, list[str]] = field(default_factory=dict)  # provider -> engagement ids
    spend_limit: float = 0.0  # hard zero-spend guard; anything above 0 needs an explicit change by the user

    @classmethod
    def load(cls, path: Path | None) -> "Policy":
        if path and path.exists():
            try:
                raw = json.loads(path.read_text())
                return cls(**{k: raw[k] for k in cls.__dataclass_fields__ if k in raw})
            except (ValueError, TypeError):
                pass
        return cls()

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.__dict__, indent=2))


# ------------------------------------------------------------------------------------------------ providers
class Provider:
    name = "provider"
    local = False

    def models(self) -> list[dict[str, Any]]:
        raise NotImplementedError

    def reachable(self) -> tuple[bool, str]:
        raise NotImplementedError

    def chat(self, model: str, messages: list[dict[str, str]], *, timeout: float, json_mode: bool,
             options: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """(reply text, usage) or raise GatewayError."""
        raise NotImplementedError


def _post(url: str, body: dict, headers: dict[str, str], timeout: float) -> dict:
    request = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise GatewayError("rate_limited") from exc
        raise GatewayError(f"http_{exc.code}") from exc
    except (OSError, ValueError) as exc:
        raise GatewayError(f"{type(exc).__name__}: {exc}") from exc


class OllamaProvider(Provider):
    name, local = "ollama", True

    def __init__(self, base_url: str | None = None):
        self.base_url = (base_url or os.environ.get("GENESIS_OLLAMA_URL") or os.environ.get("OLLAMA_HOST")
                         or "http://127.0.0.1:11434").rstrip("/")

    def _get(self, path: str) -> dict:
        with urllib.request.urlopen(f"{self.base_url}{path}", timeout=5) as response:
            return json.load(response)

    def reachable(self) -> tuple[bool, str]:
        try:
            self._get("/api/tags")
            return True, ""
        except (OSError, ValueError) as exc:
            return False, f"Ollama is not reachable at {self.base_url} ({type(exc).__name__})."

    def models(self) -> list[dict[str, Any]]:
        try:
            listed = self._get("/api/tags").get("models", [])
        except (OSError, ValueError):
            return []
        out = []
        for m in listed:
            details = m.get("details") or {}
            out.append({"provider": self.name, "model": m.get("name", ""), "size_gb": round(m.get("size", 0) / 1e9, 2),
                        "parameters": details.get("parameter_size", ""), "family": details.get("family", ""),
                        "local": True})
        return out

    def chat(self, model, messages, *, timeout, json_mode, options):
        body = {"model": model, "stream": False, "messages": messages, "keep_alive": options.get("keep_alive", "3m"),
                "options": {"num_ctx": options.get("num_ctx", 8192), "temperature": options.get("temperature", 0.1)}}
        if options.get("num_predict"):
            body["options"]["num_predict"] = options["num_predict"]
        if json_mode:
            body["format"] = options.get("schema") or "json"
        if model.startswith("qwen3"):
            body["think"] = False
        data = _post(f"{self.base_url}/api/chat", body, {}, timeout)
        text = (data.get("message") or {}).get("content")
        if not isinstance(text, str):
            raise GatewayError("empty_reply")
        return text, {"prompt_tokens": data.get("prompt_eval_count"), "output_tokens": data.get("eval_count")}


class OpenAICompatibleProvider(Provider):
    """Any endpoint that speaks the OpenAI chat-completions format (xAI Grok, and others the user adds)."""

    local = False

    def __init__(self, name: str, base_url: str, key_env: str, default_models: list[str]):
        self.name, self.base_url, self.key_env, self.default_models = name, base_url.rstrip("/"), key_env, default_models

    def _key(self) -> str:
        return os.environ.get(self.key_env, "")

    def reachable(self) -> tuple[bool, str]:
        return (True, "") if self._key() else (False, f"No API key in {self.key_env}.")

    def models(self) -> list[dict[str, Any]]:
        if not self._key():
            return []
        return [{"provider": self.name, "model": m, "size_gb": 0, "parameters": "", "family": "", "local": False}
                for m in self.default_models]

    def chat(self, model, messages, *, timeout, json_mode, options):
        body: dict[str, Any] = {"model": model, "messages": messages, "temperature": options.get("temperature", 0.1)}
        if json_mode:
            schema = options.get("schema")
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "schema": schema}} \
                if schema else {"type": "json_object"}
        data = _post(f"{self.base_url}/chat/completions", body, {"Authorization": f"Bearer {self._key()}"}, timeout)
        try:
            text = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("empty_reply") from exc
        usage = data.get("usage") or {}
        return text, {"prompt_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens")}


class GeminiProvider(Provider):
    name, local = "gemini", False
    key_env = "GEMINI_API_KEY"

    def __init__(self, default_models: list[str] | None = None):
        self.default_models = default_models or ["gemini-2.5-flash"]

    def reachable(self) -> tuple[bool, str]:
        return (True, "") if os.environ.get(self.key_env) else (False, f"No API key in {self.key_env}.")

    def models(self) -> list[dict[str, Any]]:
        if not os.environ.get(self.key_env):
            return []
        return [{"provider": self.name, "model": m, "size_gb": 0, "parameters": "", "family": "gemini", "local": False}
                for m in self.default_models]

    def chat(self, model, messages, *, timeout, json_mode, options):
        system = "\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        body: dict[str, Any] = {"contents": contents, "generationConfig": {"temperature": options.get("temperature", 0.1)}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            body["generationConfig"]["responseMimeType"] = "application/json"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        data = _post(url, body, {"x-goog-api-key": os.environ.get(self.key_env, "")}, timeout)
        try:
            text = "".join(p.get("text", "") for p in data["candidates"][0]["content"]["parts"])
        except (KeyError, IndexError, TypeError) as exc:
            raise GatewayError("empty_reply") from exc
        usage = data.get("usageMetadata") or {}
        return text, {"prompt_tokens": usage.get("promptTokenCount"), "output_tokens": usage.get("candidatesTokenCount")}


def default_providers() -> list[Provider]:
    return [OllamaProvider(),
            GeminiProvider(),
            OpenAICompatibleProvider("grok", "https://api.x.ai/v1", "XAI_API_KEY", ["grok-3-mini"])]


# ------------------------------------------------------------------------------------------------- routing
def _role_fit(model: dict[str, Any], role: str) -> float:
    """How well a model's kind suits a role, from its name and family. Benchmarks override this when present."""
    name = model["model"].casefold()
    coder = any(w in name for w in ("coder", "code", "starcoder", "deepseek-coder"))
    embed = "embed" in name
    if embed:
        return 0.0
    if role == "code":
        return 1.0 if coder else 0.5
    if role in ("reason", "extract"):
        return 0.6 if coder else 1.0
    return 0.5 if coder else 1.0  # chat


def _size_score(model: dict[str, Any]) -> float:
    match = re.search(r"(\d+(?:\.\d+)?)\s*b", str(model.get("parameters") or model["model"]), re.I)
    return float(match.group(1)) if match else model.get("size_gb", 0) * 2


def _fits_memory(model: dict[str, Any]) -> bool:
    """A local model is used only if it can run without pushing the Mac into swap (same rule as the maker)."""
    from audit_agent.workpapers.maker import SHARE_OF_RAM, _total_gb
    total = _total_gb()
    return not total or model.get("size_gb", 0) * 1.25 + 0.3 <= SHARE_OF_RAM * total


@dataclass
class Call:
    role: str
    messages: list[dict[str, str]]
    confidential: bool = True          # carries client evidence unless the caller says otherwise
    engagement_id: str = ""
    json_keys: tuple[str, ...] = ()    # when set, the reply must be a JSON object with these keys
    timeout: float = 120.0
    retries: int = 1
    options: dict[str, Any] = field(default_factory=dict)
    prefer_local: bool = True
    schema: dict[str, Any] | None = None  # when set, the reply is held to this JSON schema (as far as the provider can)
    model: str = ""                    # one model for a whole assignment, so a small Mac never swaps between two


@dataclass
class Reply:
    text: str
    data: dict[str, Any] | None
    provider: str
    model: str
    seconds: float
    usage: dict[str, Any]


class Gateway:
    def __init__(self, home: Path | None = None, providers: list[Provider] | None = None):
        self.home = Path(home) if home else None
        self.providers = providers if providers is not None else default_providers()
        self.policy = Policy.load(self.home / "model_policy.json" if self.home else None)
        self._lock = threading.Lock()  # one model call at a time: a 16 GB Mac cannot hold two large models
        self.benchmarks: dict[str, dict[str, float]] = {}
        if self.home and (self.home / "model_benchmarks.json").exists():
            try:
                self.benchmarks = json.loads((self.home / "model_benchmarks.json").read_text())
            except ValueError:
                self.benchmarks = {}

    # ------------------------------------------------------------------ permissions
    def permitted(self, provider: Provider, call: Call | None = None) -> tuple[bool, str]:
        if provider.local:
            return True, ""
        if not self.policy.external_enabled.get(provider.name):
            return False, f"{provider.name} is not enabled. External providers are off unless you turn one on."
        if self.policy.spend_limit <= 0 and not self.policy.free_tier_confirmed.get(provider.name):
            return False, (f"Zero-spend guard: {provider.name} has not been confirmed as free of charge, "
                           "so it is not used.")
        if call is not None and call.confidential and \
                call.engagement_id not in self.policy.approved_engagements.get(provider.name, []):
            return False, (f"This request carries client evidence, and engagement {call.engagement_id or '(none)'} "
                           f"has not been approved for {provider.name}. It stays local.")
        return True, ""

    # ------------------------------------------------------------------ discovery
    def status(self) -> dict[str, Any]:
        out = {"checked_at": _now(), "providers": [], "reasoning_available": False}
        for provider in self.providers:
            ok, why = provider.reachable()
            allowed, reason = self.permitted(provider)
            models = provider.models() if ok else []
            out["providers"].append({"provider": provider.name, "local": provider.local, "reachable": ok,
                                     "permitted": allowed, "reason": why or reason, "models": models})
            if ok and allowed and any(_role_fit(m, "chat") > 0 for m in models):
                out["reasoning_available"] = True
        if not out["reasoning_available"]:
            out["message"] = ("No reasoning model is available right now. Your data, workspaces and knowledge are all "
                              "still here, and the calculation, matching and checking engines still run; answers that "
                              "need the AI to reason are not given until a model is available again.")
        return out

    def candidates(self, call: Call) -> list[tuple[Provider, dict[str, Any]]]:
        found = []
        for provider in self.providers:
            if not self.permitted(provider, call)[0] or not provider.reachable()[0]:
                continue
            for model in provider.models():
                if call.model and model["model"] != call.model:
                    continue
                fit = _role_fit(model, call.role)
                if fit <= 0 or (provider.local and not _fits_memory(model)):
                    continue
                bench = self.benchmarks.get(model["model"], {}).get(call.role)
                score = (bench if bench is not None else fit) * 100 + min(_size_score(model), 15)
                if provider.local and call.prefer_local:
                    score += 1000
                found.append((score, provider, model))
        found.sort(key=lambda x: -x[0])
        return [(p, m) for _, p, m in found]

    # ------------------------------------------------------------------ calls
    def ask(self, call: Call) -> Reply:
        if call.schema:
            call.options = {**call.options, "schema": call.schema}
            call.json_keys = call.json_keys or tuple(call.schema.get("required", ()))
        options = self.candidates(call)
        if not options:
            raise GatewayError(self.status().get("message") or "No permitted model is available for this task.")
        errors = []
        for provider, model in options[:3]:  # fallback policy: the next suitable model if one fails
            for attempt in range(call.retries + 1):
                start = time.monotonic()
                try:
                    with self._lock:
                        text, usage = provider.chat(model["model"], call.messages, timeout=call.timeout,
                                                    json_mode=bool(call.json_keys), options=call.options)
                    data = None
                    if call.json_keys:
                        data = parse_json(text)
                        missing = [k for k in call.json_keys if data is None or k not in data]
                        if missing:
                            raise GatewayError(f"structured reply missing {missing}")
                    seconds = time.monotonic() - start
                    self._log(provider, model["model"], call, seconds, "ok", usage)
                    return Reply(text, data, provider.name, model["model"], seconds, usage)
                except GatewayError as exc:
                    seconds = time.monotonic() - start
                    self._log(provider, model["model"], call, seconds, str(exc), {})
                    errors.append(f"{provider.name}/{model['model']}: {exc}")
                    if str(exc) == "rate_limited":
                        time.sleep(min(2 ** attempt, 8))
        raise GatewayError("Every suitable model failed: " + "; ".join(errors[-4:]))

    def _log(self, provider: Provider, model: str, call: Call, seconds: float, outcome: str, usage: dict) -> None:
        if not self.home:
            return
        self.home.mkdir(parents=True, exist_ok=True)
        entry = {"at": _now(), "provider": provider.name, "model": model, "role": call.role, "local": provider.local,
                 "engagement": call.engagement_id, "seconds": round(seconds, 2), "outcome": outcome,
                 "prompt_chars": sum(len(m.get("content", "")) for m in call.messages), **{k: v for k, v in usage.items()}}
        with (self.home / "model_usage.jsonl").open("a") as handle:
            handle.write(json.dumps(entry) + "\n")

    # ------------------------------------------------------------------ benchmarks
    def benchmark(self, cases: list[dict[str, Any]], models: list[str] | None = None) -> dict[str, dict[str, float]]:
        """Run identical cases on each local model and store the share each gets right, per role.
        A case: {"role": "extract", "messages": [...], "expect": "substring or regex"}."""
        results: dict[str, dict[str, list[bool]]] = {}
        for provider in self.providers:
            if not provider.local or not provider.reachable()[0]:
                continue
            for model in provider.models():
                if models and model["model"] not in models:
                    continue
                for case in cases:
                    try:
                        text, _ = provider.chat(model["model"], case["messages"], timeout=180, json_mode=False, options={})
                        ok = bool(re.search(case["expect"], text, re.I | re.S))
                    except GatewayError:
                        ok = False
                    results.setdefault(model["model"], {}).setdefault(case["role"], []).append(ok)
        scores = {m: {r: sum(v) / len(v) for r, v in roles.items()} for m, roles in results.items()}
        self.benchmarks.update(scores)
        if self.home:
            (self.home / "model_benchmarks.json").write_text(json.dumps(self.benchmarks, indent=2))
        return scores


def parse_json(text: str) -> dict[str, Any] | None:
    """The first JSON object in a reply, also when it is wrapped in a code fence or prose."""
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    candidates = [fenced.group(1)] if fenced else []
    start = text.find("{")
    if start >= 0:
        candidates.append(text[start: text.rfind("}") + 1])
    for chunk in candidates:
        try:
            value = json.loads(chunk)
            if isinstance(value, dict):
                return value
        except ValueError:
            continue
    return None
