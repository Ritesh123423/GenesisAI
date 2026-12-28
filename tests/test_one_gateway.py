"""Every call to a language model goes through audit_agent/genesis/gateway.py, and the gateway keeps its promises:
one model of at most 9B, never two in memory, a window of at most 8,192 tokens, out of memory when a job is done, and
nothing but column headings and five masked rows for an external provider."""

from __future__ import annotations

import ast
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import pytest

from audit_agent.agent.model_runtime import ModelRuntime
from audit_agent.agent.ollama_client import OllamaClient, OllamaError
from audit_agent.genesis import gateway
from audit_agent.genesis.gateway import Call, Gateway, GatewayError, NotPermitted, OllamaProvider, Outline, Policy, Provider
from audit_agent.workpapers import maker

APP = Path(gateway.__file__).resolve().parents[1]
# Whatever can open a connection, and every library that wraps a model.
CONNECTS = {"urllib.request", "urllib3", "http.client", "requests", "httpx", "aiohttp", "socket", "websocket", "websockets", "pycurl",
            "ollama", "openai", "anthropic", "google.generativeai", "google.genai", "groq", "mistralai", "cohere", "litellm", "langchain",
            "langchain_openai", "langchain_ollama", "langchain_community", "llama_cpp", "mlx_lm", "transformers", "huggingface_hub", "vllm"}
PROGRAMS = {"ollama", "curl", "wget", "nc", "/usr/bin/curl", "/usr/bin/nc", "/usr/local/bin/ollama", "/opt/homebrew/bin/ollama"}


def model_access(source: str) -> list[str]:
    """What in this source reaches a model, or could, without the gateway."""
    found = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module, *(f"{node.module}.{a.name}" for a in node.names)]
        elif isinstance(node, ast.Call):
            called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            words = [c.value for a in node.args for c in ast.walk(a) if isinstance(c, ast.Constant) and isinstance(c.value, str)]
            if called in ("import_module", "__import__"):
                names = words
            if called in ("run", "Popen", "call", "check_call", "check_output", "system", "popen"):
                found += [f"line {node.lineno}: runs {w!r}" for w in words if w.split(" ")[0] in PROGRAMS]
        elif isinstance(node, ast.Attribute) and node.attr in ("urlopen", "_send", "_post") and node.attr != "":
            owner = getattr(node.value, "id", getattr(node.value, "attr", ""))
            if node.attr == "urlopen" or owner == "gateway":
                found.append(f"line {node.lineno}: uses {owner}.{node.attr}")
        found += [f"line {node.lineno}: imports {n}" for n in names
                  if n in CONNECTS or any(n.startswith(c + ".") for c in CONNECTS if c != "socket")]
    return found


def test_no_other_module_reaches_a_model():
    modules = [p for p in APP.rglob("*.py") if p != Path(gateway.__file__).resolve()]
    assert len(modules) > 60
    found = {str(p.relative_to(APP)): access for p in modules if (access := model_access(p.read_text(encoding="utf-8")))}
    assert not found, f"Only genesis/gateway.py may talk to a model: {found}"
    page = (APP / "web" / "static" / "index.html").read_text(encoding="utf-8")
    assert not any(x in page for x in (":11434/api", "generativelanguage", "api.openai", "api.x.ai", "api.anthropic"))


@pytest.mark.parametrize("line", [
    "import requests", "from urllib.request import urlopen", "import urllib.request", "import http.client", "from http import client",
    "import socket", "import ollama", "from openai import OpenAI", "import importlib; importlib.import_module('httpx')",
    "import subprocess; subprocess.run(['ollama', 'run', 'x'])", "import subprocess; subprocess.run(['curl', 'http://localhost'])",
    "import os; os.system('ollama run qwen2.5:3b hi')", "from audit_agent.genesis import gateway; gateway._send('http://x')",
    "from langchain_ollama import ChatOllama", "from google import genai"])
def test_the_check_notices_every_way_around_the_gateway(line):
    assert model_access(line)


def test_every_way_to_the_model_in_the_program_ends_in_the_gateway(tmp_path):
    asked = []

    def send(url, body=None, headers=None, timeout=5):
        asked.append(url.rsplit("/", 1)[-1])
        if body is None:
            return json.dumps({"models": [{"name": gateway.DEFAULT_MODEL}] if url.endswith("tags") else []})
        return json.dumps({"message": {"content": "fine"}})

    with mock.patch.object(gateway, "_send", side_effect=send), mock.patch("urllib.request.urlopen", side_effect=AssertionError("around the gateway")):
        assert OllamaClient().chat([{"role": "user", "content": "x"}])["message"]["content"] == "fine"
        assert maker._ask([{"role": "user", "content": "x"}]) == "fine"
        assert Gateway(tmp_path).ask(Call("chat", [{"role": "user", "content": "x"}])).text == "fine"
        assert ModelRuntime(tmp_path / "model_config.json").run_inference_test()["ok"]
    assert asked.count("chat") == 4


# ----------------------------------------------------------------------------------- the one local model
@pytest.fixture
def ollama():
    """A stand-in for Ollama that keeps what it holds in memory, as the real one does."""
    seen: list[tuple[str, dict]] = []
    memory: list[str] = []
    most = [0]

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            self.reply({"models": [{"name": n, "model": n} for n in (memory if self.path == "/api/ps" else ["qwen2.5-coder:7b", "qwen2.5:3b", "big"])]
                        if self.path == "/api/ps" else [{"name": "qwen2.5-coder:7b"}, {"name": "qwen2.5:3b"},
                                                        {"name": "big", "details": {"parameter_size": "14.8B"}}]})

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, body))
            if self.path == "/api/generate" and body.get("keep_alive") == 0:
                memory.remove(body["model"])
            elif body["model"] not in memory:
                memory.append(body["model"])
            most[0] = max(most[0], len(memory))
            self.reply({"message": {"content": "fine"}, "done": True})

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{server.server_address[1]}"
    gateway.configure(base_url=url)
    gateway._local.looked = ("", "", 0.0)
    yield type("Ollama", (), {"seen": seen, "memory": memory, "most": most, "url": url})
    gateway.configure()
    gateway._local.used, gateway._local.looked = "", ("", "", 0.0)
    server.shutdown()
    server.server_close()


def chats(ollama):
    return [b for p, b in ollama.seen if p == "/api/chat"]


def test_the_limits_hold_whatever_a_caller_asks_for(ollama):
    client = OllamaClient(num_ctx=32768, keep_alive="24h")
    client.chat([{"role": "user", "content": "x"}])
    OllamaProvider().chat("qwen2.5-coder:7b", [{"role": "user", "content": "x"}], timeout=5, json_mode=False,
                          options={"num_ctx": 16000, "keep_alive": "-1"})
    maker._ask([{"role": "user", "content": "x"}], context=12288)
    assert {b["model"] for b in chats(ollama)} == {"qwen2.5-coder:7b"}
    assert {b["options"]["num_ctx"] for b in chats(ollama)} == {8192} and {b["keep_alive"] for b in chats(ollama)} == {"5m"}


@pytest.mark.parametrize("model", ["qwen2.5-coder:14b", "llama3:70b", "big"])
def test_a_model_larger_than_9b_is_refused_everywhere(ollama, tmp_path, model):
    with pytest.raises(OllamaError) as told:
        OllamaClient(model=model).chat([{"role": "user", "content": "x"}])
    assert "larger than this program may use" in str(told.value) and told.value.category == "not_permitted"
    with pytest.raises(OSError):
        maker._ask([{"role": "user", "content": "x"}], model=model)
    with pytest.raises(GatewayError):
        Gateway(tmp_path).ask(Call("chat", [{"role": "user", "content": "x"}], model=model))
    assert not chats(ollama)
    if model != "big":  # its name does not tell
        with pytest.raises(ValueError, match="larger"):
            ModelRuntime(tmp_path / "c.json").save({"model": model})


def test_settings_cannot_go_past_the_limits(tmp_path):
    runtime = ModelRuntime(tmp_path / "c.json")
    for bad in ({"num_ctx": 12288}, {"keep_alive": "15m"}, {"keep_alive": "-1"}):
        with pytest.raises(ValueError):
            runtime.save(bad)
    active = runtime.active
    assert (active["model"], active["num_ctx"], active["keep_alive"]) == ("qwen2.5-coder:7b", 8192, "5m")


def test_two_models_are_never_in_memory_together(ollama):
    ollama.memory.append("qwen2.5:3b")          # left there by an earlier version
    OllamaClient().chat([{"role": "user", "content": "x"}])
    assert ollama.memory == ["qwen2.5-coder:7b"]
    OllamaClient(model="qwen2.5:3b").chat([{"role": "user", "content": "x"}])   # the user changed the setting
    threads = [threading.Thread(target=lambda m=m: OllamaClient(model=m).chat([{"role": "user", "content": "x"}]))
               for m in ("qwen2.5-coder:7b", "qwen2.5:3b") * 4]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert ollama.most[0] == 1 and len(ollama.memory) == 1


def test_the_model_leaves_memory_when_the_last_job_ends(ollama):
    with gateway.job():
        with gateway.job():
            OllamaClient().chat([{"role": "user", "content": "x"}])
        assert ollama.memory  # another job still runs
    assert not ollama.memory
    before = len(ollama.seen)
    with gateway.job():
        pass
    assert len(ollama.seen) == before  # nothing to unload when no model was used


def test_nothing_is_loaded_when_the_mac_has_no_room(ollama):
    tags = [{"name": "qwen2.5-coder:7b", "size": 4_700_000_000}]
    with mock.patch.object(gateway, "installed", return_value=tags), mock.patch.object(gateway, "free_gb", return_value=6.0), \
            pytest.raises(OllamaError, match="Close some apps"):
        OllamaClient().chat([{"role": "user", "content": "x"}])
    assert not chats(ollama)


# ---------------------------------------------------------------------------------- the external provider
class Outside(Provider):
    name, local = "cloud", False

    def __init__(self):
        self.got: list[list[dict[str, str]]] = []

    def reachable(self):
        return True, ""

    def models(self):
        return [{"provider": self.name, "model": "cloud-model", "size_gb": 0, "parameters": "", "local": False}]

    def chat(self, model, messages, *, timeout, json_mode, options):
        self.got.append(messages)
        return '{"task": "ok"}', {}


ROWS = [["Mehta Textiles", "27AAPFU0939F1ZV", "50100234567890", 452000.0, "31-03-2026", "r.mehta@example.com"],
        ["Iyer & Sons", "AAPFU0939F", "+91 98765 43210", "4,52,000.00 Dr", "2026-03-31", None]] + \
       [[f"Party {chr(65 + n)}", "", "", 1000 + n, "", ""] for n in range(20)]
HEADINGS = ["Party", "GSTIN", "Account No", "Closing balance", "Date", "E-mail"]


def opened(outside, tmp_path):
    gw = Gateway(tmp_path, providers=[outside])
    gw.policy = Policy(external_enabled={"cloud": True}, free_tier_confirmed={"cloud": True}, approved_engagements={"cloud": ["E1"]})
    return gw


def test_an_external_provider_gets_headings_and_five_masked_rows_and_nothing_else(tmp_path):
    outside = Outside()
    call = Call("reason", [{"role": "system", "content": "EVIDENCE: Mehta Textiles owes 452000"}, {"role": "user", "content": "whole file here"}],
                engagement_id="E1", json_keys=("task",), instruction="Return a plan.",
                request="Check mehta textiles and IYER & SONS of Sunrise Steel Pvt Ltd, mail r.mehta@example.com",
                outline=Outline([{"headings": HEADINGS, "rows": ROWS}]))
    assert opened(outside, tmp_path).ask(call).provider == "cloud"
    sent = json.dumps(outside.got)
    for secret in ("mehta", "iyer", "sunrise", "27AAPFU0939F1ZV", "AAPFU0939F", "50100234567890", "98765", "example.com", "Party A", "EVIDENCE", "whole file"):
        assert secret.casefold() not in sent.casefold(), secret
    for there in (*HEADINGS, "452000.0", "4,52,000.00 Dr", "31-03-2026", "name 1", "Return a plan."):
        assert there in sent, there
    assert "row 5" in sent and "row 6" not in sent and "1003" not in sent


def test_a_request_that_carries_file_contents_is_never_sent(tmp_path):
    outside = Outside()
    for messages in ([{"role": "user", "content": "Party | GSTIN | Amount\nMehta | x | 5"}], [{"role": "user", "content": "Mehta 4500 1200"}],
                     [{"role": "system", "content": "word " * 400}, {"role": "user", "content": "x"}]):
        with pytest.raises(GatewayError, match="never leave this computer"):
            opened(outside, tmp_path).ask(Call("chat", messages, engagement_id="E1"))
    assert not outside.got
    with pytest.raises(NotPermitted):
        gateway.outgoing(Call("chat", [{"role": "user", "content": "a\tb"}]))


def test_the_slot_is_off_until_it_is_switched_on_in_the_settings(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-value")
    runtime = ModelRuntime(tmp_path / "model_config.json")
    runtime.apply(None)
    posted = []
    monkeypatch.setattr(gateway, "_send", lambda url, *a, **k: posted.append(url) or (_ for _ in ()).throw(OSError("off")))
    try:
        assert gateway.external_settings()["provider"] == ""
        call = Call("reason", [{"role": "user", "content": "x"}], engagement_id="E1", outline=Outline([]), request="x")
        with pytest.raises(GatewayError):
            Gateway(tmp_path / "home").ask(call)
        assert not any("google" in u for u in posted)
        gateway.save_external(runtime.policy_path, "gemini", True, ["E1"])
        with pytest.raises(GatewayError):
            Gateway(tmp_path / "home").ask(call)
        assert any("google" in u for u in posted)
        posted.clear()
        with pytest.raises(GatewayError):  # another engagement was not approved
            Gateway(tmp_path / "home").ask(Call("reason", [], engagement_id="E2", outline=Outline([]), request="x"))
        assert not any("google" in u for u in posted)
        gateway.save_external(runtime.policy_path, "", False, [])
        assert gateway.external_settings()["provider"] == "" and Policy.load(runtime.policy_path) == Policy()
    finally:
        gateway.configure()


def test_a_model_that_has_just_left_memory_does_not_block_the_next_one():
    """macOS hands memory back a few seconds later: a message sent right after a job was refused for want of room."""
    levels = iter([6.0, 6.5, 13.0])
    with mock.patch.object(gateway, "free_gb", side_effect=lambda: next(levels)), mock.patch.object(gateway.time, "sleep"):
        assert gateway.room_for(4.7, just_freed=True) == 13.0
    with mock.patch.object(gateway, "free_gb", return_value=6.0), mock.patch.object(gateway.time, "sleep", side_effect=AssertionError):
        assert gateway.room_for(4.7) == 6.0


def test_the_user_is_told_why_a_model_was_not_loaded():
    from audit_agent.agent.engagement_assistant import EngagementAssistantService as Service
    why = gateway.no_room(6.0, 4.7)
    assert Service._ollama_failure_message("not_permitted", OllamaError(why, "not_permitted")) == why and "Close some apps" in why
