"""Token-aware context budgeting.

Ollama has no tokenizer endpoint, so sizes are estimated. The weights were
fitted to real ``qwen2.5:3b`` counts (prose, tool schemas, spreadsheet JSON,
digit runs, Indian amounts, Devanagari) and err on the high side by 5-29%.
The estimate is only used to pack requests: the hard guarantee is
``truncate: false``, which makes Ollama refuse an oversized request.
"""

from __future__ import annotations

import json
import math
import re
from typing import Any

RESERVED_OUTPUT_TOKENS = 700
SAFETY_FRACTION = 0.05
MESSAGE_OVERHEAD = 8
OMITTED_MARK = "[… omitted to fit the model's context window]"

_OVERFLOW = re.compile(r"\((\d+) tokens\) exceeds the available context size \((\d+) tokens\)")


def estimate_tokens(text: str) -> int:
    if not text:
        return 0
    digits = wide = upper = punctuation = other = 0
    for char in text:
        if ord(char) > 127:
            wide += 1
        elif "0" <= char <= "9":
            digits += 1
        elif "A" <= char <= "Z":
            upper += 1
        elif char.isalnum() or char.isspace():
            other += 1
        else:
            punctuation += 1
    weighted = 1.1 * digits + 1.2 * wide + 0.45 * upper + 0.6 * punctuation + 0.2 * other
    return int(math.ceil(weighted * 1.08)) + 1


def estimate_request(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> int:
    total = 0
    for message in messages:
        total += estimate_tokens(str(message.get("content") or "")) + MESSAGE_OVERHEAD
        if message.get("tool_calls"):
            total += estimate_tokens(json.dumps(message["tool_calls"], default=str))
    if tools:
        total += estimate_tokens(json.dumps(tools, default=str))
    return total


def input_budget(window: int, reserved_output: int = RESERVED_OUTPUT_TOKENS) -> int:
    """Tokens available for everything sent to the model."""
    return max(0, window - reserved_output - int(window * SAFETY_FRACTION))


def overflow_counts(message: str) -> tuple[int, int] | None:
    """Read ``(prompt_tokens, window)`` from Ollama's refusal text."""
    match = _OVERFLOW.search(message or "")
    return (int(match.group(1)), int(match.group(2))) if match else None


def shrink_json(value: Any, list_limit: int = 50, text_limit: int = 2000) -> tuple[Any, bool]:
    """Shorten long lists and strings while keeping the structure valid."""
    changed = False

    def walk(item: Any) -> Any:
        nonlocal changed
        if isinstance(item, str):
            if len(item) > text_limit:
                changed = True
                return item[:text_limit] + "…"
            return item
        if isinstance(item, dict):
            return {key: walk(entry) for key, entry in item.items()}
        if isinstance(item, (list, tuple)):
            if len(item) > list_limit:
                changed = True
                return [walk(entry) for entry in item[:list_limit]] + [{"_omitted_items": len(item) - list_limit}]
            return [walk(entry) for entry in item]
        return item

    return walk(value), changed


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def fit_json(value: Any, max_tokens: int) -> tuple[str, bool]:
    """Serialise ``value`` as valid JSON within ``max_tokens``. Never slices text."""
    text = _dumps(value)
    if estimate_tokens(text) <= max_tokens:
        return text, False
    for list_limit, text_limit in ((20, 800), (10, 400), (5, 200), (3, 120), (1, 80)):
        candidate, _ = shrink_json(value, list_limit, text_limit)
        text = _dumps(candidate)
        if estimate_tokens(text) <= max_tokens:
            return text, True
    if isinstance(value, dict):
        kept, _ = shrink_json(value, 1, 80)
        omitted: list[str] = []
        while len(kept) > 0 and estimate_tokens(_dumps({**kept, "_omitted_keys": omitted})) > max_tokens:
            largest = max(kept, key=lambda key: len(_dumps(kept[key])))
            kept.pop(largest)
            omitted.append(str(largest))
        text = _dumps({**kept, "_omitted_keys": omitted})
        if estimate_tokens(text) <= max_tokens:
            return text, True
    return _dumps({"_omitted": "This result was too large for the model's context window."}), True


def fit_lines(text: str, max_tokens: int) -> tuple[str, bool]:
    """Keep whole lines from the start and end of ``text`` within ``max_tokens``.

    The end is kept because that is where the user's question is placed.
    """
    if estimate_tokens(text) <= max_tokens:
        return text, False
    lines = text.split("\n")
    mark = estimate_tokens(OMITTED_MARK)
    tail: list[str] = []
    used = mark
    for line in reversed(lines):
        cost = estimate_tokens(line)
        if tail and used + cost > max_tokens // 2:
            break
        tail.append(line)
        used += cost
    head: list[str] = []
    for line in lines[: len(lines) - len(tail)]:
        cost = estimate_tokens(line)
        if used + cost > max_tokens:
            break
        head.append(line)
        used += cost
    return "\n".join(head + [OMITTED_MARK] + list(reversed(tail))), True


def compact_tools(tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shorten tool descriptions; names, parameters and types are unchanged."""
    compacted = []
    for tool in tools:
        function = dict(tool.get("function") or {})
        description = str(function.get("description") or "")
        function["description"] = re.split(r"(?<=\.)\s", description, maxsplit=1)[0][:110]
        parameters = function.get("parameters")
        if isinstance(parameters, dict):
            properties = {name: {k: v for k, v in spec.items() if k != "description"}
                          for name, spec in (parameters.get("properties") or {}).items() if isinstance(spec, dict)}
            function["parameters"] = {**parameters, "properties": properties}
        compacted.append({**tool, "function": function})
    return compacted


def budgeted_chat(client: Any, messages: list[dict[str, Any]],
                  tools: list[dict[str, Any]] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
    """Fit a request to the client's window, send it, and retry once if refused.

    Returns the model response and a report of anything that was left out.
    """
    window = int(getattr(client, "num_ctx", 4096))
    sent_tools = tools
    if sent_tools and estimate_request(messages, sent_tools) > input_budget(window):
        sent_tools = compact_tools(sent_tools)
    fitted, report = fit_messages(messages, sent_tools, window)
    try:
        return client.chat(fitted, tools=sent_tools), report
    except Exception as exc:
        if getattr(exc, "category", "") != "context_exceeded":
            raise
        # The estimate was too low for this content: scale it by the real count.
        actual = getattr(exc, "prompt_tokens", None) or int(window * 1.25)
        scale = max(0.3, min(0.85, input_budget(window) / actual * 0.9))
        sent_tools = compact_tools(tools) if tools else tools
        fitted, report = fit_messages(messages, sent_tools, window, scale=scale)
        report["retried_after_overflow"] = True
        return client.chat(fitted, tools=sent_tools), report


def fit_messages(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, window: int,
                 reserved_output: int = RESERVED_OUTPUT_TOKENS,
                 scale: float = 1.0) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Return a copy of ``messages`` that fits the window, plus what was left out.

    In order: reduce earlier turns to what was asked and answered, drop the
    oldest of them, shorten tool results, then shorten the current request. The
    caller's history is not modified.
    """
    budget = int(input_budget(window, reserved_output) * scale)
    fitted = [dict(message) for message in messages]
    report = {"budget_tokens": budget, "dropped_messages": 0, "shortened_tool_results": 0,
              "shortened_request": False, "compacted_history": False}

    def size() -> int:
        return estimate_request(fitted, tools)

    last_user = max((i for i, m in enumerate(fitted) if m.get("role") == "user"), default=None)
    first = 1 if fitted and fitted[0].get("role") == "system" else 0
    if last_user is not None and size() > budget:
        # Earlier evidence excerpts are supplied again with the current request.
        for position in range(first, last_user):
            content = str(fitted[position].get("content") or "")
            if fitted[position].get("role") == "user" and "User request: " in content:
                fitted[position]["content"] = "Earlier request: " + content.rsplit("User request: ", 1)[1]
                report["compacted_history"] = True
            elif estimate_tokens(content) > 160:
                fitted[position]["content"] = fit_lines(content, 160)[0] if "\n" in content else content[:300] + "…"
                report["compacted_history"] = True
    if last_user is not None and size() > budget:
        # Then keep only what was asked and answered: old tool exchanges go together.
        position = first
        while position < last_user:
            message = fitted[position]
            if message.get("role") == "tool" or (message.get("role") == "assistant" and message.get("tool_calls")):
                del fitted[position]
                last_user -= 1
                report["dropped_messages"] += 1
            else:
                position += 1
    while size() > budget and last_user is not None and last_user > first:
        # Remove one whole earlier turn so tool calls never lose their results.
        end = first + 1
        while end < last_user and fitted[end].get("role") != "user":
            end += 1
        report["dropped_messages"] += end - first
        del fitted[first:end]
        last_user -= end - first

    tool_positions = [i for i, m in enumerate(fitted) if m.get("role") == "tool"]
    if size() > budget and tool_positions:
        others = size() - sum(estimate_tokens(str(fitted[i].get("content") or "")) for i in tool_positions)
        share = max(60, (budget - others) // len(tool_positions))
        for i in tool_positions:
            content = str(fitted[i].get("content") or "")
            if estimate_tokens(content) > share:
                try:
                    shortened, _ = fit_json(json.loads(content), share)
                except ValueError:
                    shortened, _ = fit_lines(content, share)
                fitted[i]["content"] = shortened
                report["shortened_tool_results"] += 1

    if size() > budget and last_user is not None:
        content = str(fitted[last_user].get("content") or "")
        others = size() - estimate_tokens(content)
        fitted[last_user]["content"], _ = fit_lines(content, max(120, budget - others))
        report["shortened_request"] = True

    report["estimated_prompt_tokens"] = size()
    return fitted, report
