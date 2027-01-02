"""The chat assistant's way to a model: tool calls, usage and plain error categories.

The connection itself, the limits on what may be loaded and the choice between the local model and a provider the user has switched on are
the gateway's (``genesis/gateway.py``). A call with tools always stays on this computer, and so does everything that holds client evidence.
"""

from __future__ import annotations

import json
import re
from typing import Any, Callable

from audit_agent.agent.context_budget import RESERVED_OUTPUT_TOKENS, estimate_request, overflow_counts
from audit_agent.genesis import gateway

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


# Request options applied to every client that does not pass its own. The web
# server sets these from the saved administrator settings, so components that
# build their own client pick them up too.
_BUILT_IN_OPTIONS: dict[str, Any] = {"timeout": 120, "num_ctx": gateway.MAX_CONTEXT, "keep_alive": gateway.KEEP_ALIVE}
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
        model: str | None = None,
        base_url: str | None = None,
        timeout_seconds: int | None = None,
        num_ctx: int | None = None,
        keep_alive: str | None = None,
    ) -> None:
        self.model = model or gateway.local_model()
        self.base_url = gateway.base_url(base_url)
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else _runtime_options["timeout"]
        self.num_ctx = num_ctx if num_ctx is not None else _runtime_options["num_ctx"]
        self.keep_alive = keep_alive if keep_alive is not None else _runtime_options["keep_alive"]
        self.last_usage: dict[str, Any] | None = None
        self.confidential: bool | None = None            # True: what is asked here holds client evidence
        self.engagement_id = ""                          # with an engagement, or a file the questions may be about, everything is client evidence,
        self.files: Callable[[], bool] = lambda: False   # whatever it looks like: a name and a figure in a sentence are no row of a table
        self.instruction = ""                            # the program's own words in the system message, which hold nothing of a client
        self.answered_by = ""                            # "ollama", or the external provider that gave the last answer

    def check_health(self) -> dict[str, Any]:
        """Check if Ollama server is running and whether the configured model is available."""
        try:
            data = gateway.ask_ollama("/api/tags", self.base_url)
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
        try:
            running = gateway.ask_ollama("/api/ps", self.base_url)["models"]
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
        confidential: bool | None = None,
    ) -> dict[str, Any]:
        """Ask for one reply. With tools the local model is called; without, the gateway chooses who answers."""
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
        self.last_usage, self.answered_by = None, "ollama"

        try:
            if not tools:
                return self._ask(payload, wait, confidential if confidential is not None else self.confidential)
            payload["tools"] = tools
            raw = gateway.chat_local(payload, base=self.base_url, timeout=wait)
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
        except gateway.GatewayError as exc:
            if isinstance(exc, gateway.NotPermitted):
                raise OllamaError(str(exc), "not_permitted") from exc
            raise OllamaError(f"The model gave no usable answer: {exc}", "invalid_response") from exc
        except gateway.HTTPError as exc:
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
        except gateway.URLError as exc:
            if isinstance(exc.reason, gateway.TIMEOUTS):
                raise OllamaError(f"Ollama request timed out after {wait} seconds.", "timeout") from exc
            raise OllamaError(f"Ollama is unavailable at {self.base_url}: {exc.reason}", "unavailable") from exc
        except gateway.TIMEOUTS as exc:
            raise OllamaError(f"Ollama request timed out after {wait} seconds.", "timeout") from exc
        except OllamaError:
            raise
        except Exception as exc:
            raise OllamaError(f"Ollama request failed: {type(exc).__name__}: {exc}", "request_failed") from exc


    def _ask(self, payload: dict[str, Any], wait: float, confidential: bool | None) -> dict[str, Any]:
        """One question without tools, through the gateway. The answer has the shape of Ollama's. What belongs to an engagement or stands beside an uploaded
        file stays with the local model, also when the caller says otherwise."""
        messages, options = payload["messages"], {**payload["options"], "keep_alive": payload["keep_alive"]}
        confidential = bool(confidential or self.engagement_id or self.files())
        call = gateway.Call("chat", messages, confidential=confidential, engagement_id=self.engagement_id, timeout=wait, retries=0,
                            options=options, prefer_local=confidential, schema=payload.get("format"), instruction=self.instruction)
        ways: list[gateway.Provider] = [gateway.OllamaProvider(self.base_url, self.model)]
        if not confidential:                             # evidence never goes out as text, not even when the engagement is approved for a provider
            ways += [p for p in gateway.default_providers() if not p.local]
        try:
            reply = gateway.Gateway(providers=ways).ask(call)
        except gateway.GatewayError as exc:
            raise self._cause(exc) from exc
        if not reply.text.strip():
            raise OllamaError("Ollama returned neither assistant text nor a tool selection.", "invalid_response")
        self.answered_by = reply.provider
        data = {"model": reply.model, "provider": reply.provider, "message": {"role": "assistant", "content": reply.text}, "done": True,
                "prompt_eval_count": reply.usage.get("prompt_tokens"), "eval_count": reply.usage.get("output_tokens"), "done_reason": reply.usage.get("ended")}
        if reply.provider == "ollama":
            self.last_usage = self._check_window(data, payload)
        return data

    def _cause(self, problem: gateway.GatewayError) -> BaseException:
        """What the local model or the connection to it said, so that every kind of failure keeps its own plain name."""
        if gateway.too_large(self.model):
            return gateway.NotPermitted(gateway.refusal(self.model))
        if not problem.failed:
            return OllamaError(str(problem), "model_unavailable")
        first: BaseException = problem.failed[-1]
        while isinstance(first, gateway.GatewayError) and first.__cause__ is not None:
            first = first.__cause__
        if isinstance(first, ValueError):
            return OllamaError("Ollama returned an invalid JSON response.", "invalid_response")
        return first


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
