"""Zero-dependency Ollama HTTP client with tool-calling & JSON fallback for Qwen 2.5 3B."""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.request
from typing import Any

from audit_agent.agent.context_budget import RESERVED_OUTPUT_TOKENS, estimate_request, overflow_counts

# The oldest Ollama release on which refusal of oversized prompts was verified.
MINIMUM_VERIFIED_OLLAMA = "0.40.19"


class OllamaError(RuntimeError):
    """Raised when Ollama cannot be reached or returns an error."""

    def __init__(self, message: str, category: str = "ollama_error",
                 prompt_tokens: int | None = None, window: int | None = None) -> None:
        super().__init__(message)
        self.category = category
        self.prompt_tokens = prompt_tokens
        self.window = window


# socket.timeout only became an alias of TimeoutError in Python 3.10.
_TIMEOUTS = (TimeoutError, socket.timeout)

# Request options applied to every client that does not pass its own. The web
# server sets these from the saved administrator settings, so components that
# build their own client pick them up too.
_BUILT_IN_OPTIONS: dict[str, Any] = {"timeout": 45, "num_ctx": 4096, "keep_alive": "15m"}
_runtime_options: dict[str, Any] = dict(_BUILT_IN_OPTIONS)


def set_runtime_options(**options: Any) -> None:
    """Replace the process-wide request options; omitted keys return to built-ins."""
    _runtime_options.clear()
    _runtime_options.update(_BUILT_IN_OPTIONS)
    _runtime_options.update({key: value for key, value in options.items() if value is not None})


def normalize_model_name(name: str) -> str:
    """Return ``name`` with Ollama's implicit ``:latest`` tag made explicit."""
    name = (name or "").strip()
    if not name:
        return ""
    return name if ":" in name.rsplit("/", 1)[-1] else f"{name}:latest"


def model_name_matches(configured: str, listed: str) -> bool:
    """Exact model match. ``qwen2.5`` means ``qwen2.5:latest``, not any tag."""
    wanted = normalize_model_name(configured)
    return bool(wanted) and wanted == normalize_model_name(listed)


class OllamaClient:
    """Lightweight client for local Ollama `/api/chat`, `/api/tags` and `/api/ps`."""

    def __init__(
        self,
        model: str = "qwen2.5:3b",
        base_url: str | None = None,
        timeout_seconds: int | None = None,
        num_ctx: int | None = None,
        keep_alive: str | None = None,
    ) -> None:
        self.model = model
        self.base_url = (base_url or os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else _runtime_options["timeout"]
        self.num_ctx = num_ctx if num_ctx is not None else _runtime_options["num_ctx"]
        self.keep_alive = keep_alive if keep_alive is not None else _runtime_options["keep_alive"]
        self.last_usage: dict[str, Any] | None = None

    def check_health(self) -> dict[str, Any]:
        """Check if Ollama server is running and whether the configured model is available."""
        url = f"{self.base_url}/api/tags"
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            return {"running": False, "base_url": self.base_url, "error": str(exc), "models": []}

        models = [m.get("name", "") for m in data.get("models", [])]
        has_model = any(model_name_matches(self.model, m) for m in models)
        return {
            "running": True,
            "base_url": self.base_url,
            "configured_model": self.model,
            "model_available": has_model,
            "models": models,
        }

    def check_loaded(self) -> dict[str, Any]:
        """Report whether the configured model is in memory, without loading it.

        ``loaded`` is ``None`` when Ollama cannot say, which is not the same as
        ``False``.
        """
        req = urllib.request.Request(f"{self.base_url}/api/ps", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            running = data["models"]
            if not isinstance(running, list):
                raise ValueError("`models` was not a list")
            loaded = any(
                model_name_matches(self.model, str(entry.get(key) or ""))
                for entry in running for key in ("name", "model")
            )
        except Exception as exc:
            return {"loaded": None, "error": f"Loaded status unavailable ({type(exc).__name__})."}
        return {"loaded": loaded, "error": None}

    def _check_window(self, data: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        """Record token use, and fail loudly if the request did not fit the window."""
        window = payload["options"]["num_ctx"]
        prompt = data.get("prompt_eval_count")
        output = data.get("eval_count")
        characters = sum(len(str(m.get("content") or "")) for m in payload["messages"])
        # Text never averages more than ten characters per token, so a request
        # this long cannot have fitted: the server ignored `truncate: false`.
        if characters // 10 > window or (prompt or 0) + (output or 0) > window:
            raise OllamaError(
                "Ollama did not keep the whole request inside the context window. "
                f"Use Ollama {MINIMUM_VERIFIED_OLLAMA} or later.",
                "context_exceeded", prompt_tokens=prompt, window=window,
            )
        return {
            "prompt_tokens": prompt, "output_tokens": output, "window": window,
            "estimated_prompt_tokens": estimate_request(payload["messages"], payload.get("tools")),
            "answer_cut_short": data.get("done_reason") == "length",
        }

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.1,
        max_tokens: int | None = None,
        response_format: dict[str, Any] | None = None,
        timeout_seconds: int | None = None,
    ) -> dict[str, Any]:
        """Send a chat completion request to Ollama `/api/chat`."""
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self.keep_alive,
            # Refuse an oversized prompt instead of silently dropping part of it.
            "truncate": False,
            "options": {"temperature": temperature, "num_ctx": self.num_ctx},
        }
        # Reserve room for the answer so generating it cannot push the prompt out.
        output_limit = max_tokens if max_tokens is not None else min(RESERVED_OUTPUT_TOKENS, max(64, self.num_ctx // 4))
        payload["options"]["num_predict"] = output_limit
        if response_format is not None:
            payload["format"] = response_format
        wait = timeout_seconds if timeout_seconds is not None else self.timeout_seconds
        self.last_usage: dict[str, Any] | None = None
        if tools:
            payload["tools"] = tools

        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=wait) as resp:
                raw = resp.read().decode("utf-8")
            try:
                data = json.loads(raw)
            except (TypeError, ValueError) as exc:
                raise OllamaError("Ollama returned an invalid JSON response.", "invalid_response") from exc
            if not isinstance(data, dict) or not isinstance(data.get("message"), dict):
                raise OllamaError("Ollama response did not contain a valid message object.", "invalid_response")
            message = data["message"]
            if not isinstance(message.get("content", ""), str):
                raise OllamaError("Ollama response content was not text.", "invalid_response")
            if "tool_calls" in message and not isinstance(message["tool_calls"], list):
                raise OllamaError("Ollama response tool_calls was not a list.", "invalid_response")
            tool_calls = message.get("tool_calls") or []
            for call in tool_calls:
                function = call.get("function") if isinstance(call, dict) else None
                if not isinstance(function, dict) or not isinstance(function.get("name"), str) or not function["name"].strip():
                    raise OllamaError("Ollama returned a malformed tool selection.", "tool_selection_failed")
                arguments = function.get("arguments", {})
                if isinstance(arguments, str):
                    try:
                        arguments = json.loads(arguments)
                    except ValueError as exc:
                        raise OllamaError("Ollama returned malformed tool arguments.", "tool_selection_failed") from exc
                if not isinstance(arguments, dict):
                    raise OllamaError("Ollama tool arguments must be a JSON object.", "tool_selection_failed")
            if not message.get("content", "").strip() and not tool_calls:
                raise OllamaError("Ollama returned neither assistant text nor a tool selection.", "invalid_response")
            self.last_usage = self._check_window(data, payload)
            return data
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            counts = overflow_counts(err_body)
            if exc.code == 400 and (counts or "context length" in err_body):
                raise OllamaError(
                    "The request is larger than the model's context window.", "context_exceeded",
                    prompt_tokens=counts[0] if counts else None, window=counts[1] if counts else self.num_ctx,
                ) from exc
            category = "model_unavailable" if exc.code == 404 else "ollama_http_error"
            safe_body = err_body[:500] or exc.reason or "No error detail returned."
            raise OllamaError(f"Ollama HTTP {exc.code}: {safe_body}", category) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, _TIMEOUTS):
                raise OllamaError(f"Ollama request timed out after {wait} seconds.", "timeout") from exc
            raise OllamaError(f"Ollama is unavailable at {self.base_url}: {exc.reason}", "unavailable") from exc
        except _TIMEOUTS as exc:
            raise OllamaError(f"Ollama request timed out after {wait} seconds.", "timeout") from exc
        except OllamaError:
            raise
        except Exception as exc:
            raise OllamaError(f"Ollama request failed: {type(exc).__name__}: {exc}", "request_failed") from exc


def extract_tool_calls(response: dict[str, Any]) -> list[dict[str, Any]]:
    """Extract tool calls from Ollama response, including JSON fallback for small models."""
    message = response.get("message", {})
    native_calls = message.get("tool_calls") or []
    parsed: list[dict[str, Any]] = []

    for call in native_calls:
        fn = call.get("function", {})
        args = fn.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                args = {}
        if fn.get("name"):
            parsed.append({"name": fn["name"], "arguments": args})

    if parsed:
        return parsed

    # Fallback: parse ```json {"name": "...", "arguments": {...}} ``` blocks if emitted as text
    content = message.get("content", "") or ""
    for match in re.finditer(r"\{[^{}]*\"name\"\s*:\s*\"([^\"]+)\"[^{}]*\"arguments\"\s*:\s*(\{.*?\})\s*\}", content, re.DOTALL):
        try:
            args = json.loads(match.group(2))
            parsed.append({"name": match.group(1), "arguments": args})
        except json.JSONDecodeError:
            continue
    return parsed
