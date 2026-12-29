"""Ollama runtime status: client, health contract, settings and interface.

Everything runs against a local stub Ollama and throwaway directories. The
interface tests feed real server payloads into the status code extracted from
index.html and run it under Node. The one real-inference test is skipped when
Ollama or the configured model is absent.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import signin

from audit_agent.agent.model_runtime import DEFAULT_MODEL, InferenceTestBusy, ModelRuntime
from audit_agent.agent.ollama_client import (
    OllamaClient, OllamaError, model_name_matches, set_runtime_options,
)
from audit_agent.web.server import WebAppState, make_handler

MODEL = DEFAULT_MODEL  # the one local model: a 7B, by the user's decision (it was a 3B before)
DEAD_URL = "http://127.0.0.1:1"
INDEX = Path(__file__).resolve().parents[1] / "audit_agent" / "web" / "static" / "index.html"
HI = [{"role": "user", "content": "hi"}]


class StubOllama:
    """A local server answering /api/tags, /api/ps and /api/chat."""

    def __init__(self) -> None:
        self.installed = [MODEL]
        self.in_memory: list[str] = []
        self.ps_status = 200
        self.chat_status = 200
        self.reply = "OK"
        self.delay = 0.0
        self.chat_requests: list[dict] = []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D102
                pass

            def _send(self, payload, status=200):
                body = json.dumps(payload).encode()
                try:
                    self.send_response(status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass

            def do_GET(self):  # noqa: N802
                if self.path == "/api/ps":
                    models = [{"name": n, "model": n} for n in stub.in_memory]
                    self._send({"models": models}, stub.ps_status)
                else:
                    self._send({"models": [{"name": n} for n in stub.installed]})

            def do_POST(self):  # noqa: N802
                raw = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                stub.chat_requests.append(json.loads(raw))
                time.sleep(stub.delay)
                self._send({"message": {"role": "assistant", "content": stub.reply}}, stub.chat_status)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


class StubCase(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ)
        environment.start()
        os.environ.pop("OLLAMA_HOST", None)
        self.addCleanup(environment.stop)
        self.addCleanup(set_runtime_options)
        self.stub = StubOllama()
        self.addCleanup(self.stub.close)
        self.tmp = Path(tempfile.mkdtemp(prefix="genesis-ollama-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def runtime(self, url: str | None = None) -> ModelRuntime:
        return ModelRuntime(self.tmp / "model_config.json", cli_base_url=url or self.stub.url)


class TestClient(StubCase):
    def client(self, **options) -> OllamaClient:
        return OllamaClient(model=MODEL, base_url=self.stub.url, **options)

    def test_reachable_and_installed(self):
        health = self.client().check_health()
        self.assertTrue(health["running"])
        self.assertTrue(health["model_available"])

    def test_installed_but_not_loaded(self):
        self.assertTrue(self.client().check_health()["model_available"])
        self.assertIs(self.client().check_loaded()["loaded"], False)

    def test_loaded(self):
        self.stub.in_memory = [MODEL]
        self.assertIs(self.client().check_loaded()["loaded"], True)

    def test_another_loaded_tag_does_not_count(self):
        self.stub.in_memory = ["qwen2.5:7b"]
        self.assertIs(self.client().check_loaded()["loaded"], False)

    def test_loaded_is_unknown_when_ps_is_unavailable(self):
        self.stub.ps_status = 404
        probe = self.client().check_loaded()
        self.assertIsNone(probe["loaded"])
        self.assertTrue(probe["error"])

    def test_status_checks_never_send_inference(self):
        self.client().check_health()
        self.client().check_loaded()
        self.assertEqual(self.stub.chat_requests, [])

    def test_model_missing(self):
        self.stub.installed = ["other:1b"]
        health = self.client().check_health()
        self.assertTrue(health["running"])
        self.assertFalse(health["model_available"])

    def test_exact_model_matching(self):
        self.assertTrue(model_name_matches("qwen2.5:3b", "qwen2.5:3b"))
        self.assertFalse(model_name_matches("qwen2.5", "qwen2.5:3b"))
        self.assertFalse(model_name_matches("qwen2.5:3b", "qwen2.5:3b-instruct"))
        self.assertFalse(model_name_matches("qwen2.5:3b", "other/qwen2.5:3b"))
        self.assertTrue(model_name_matches("qwen2.5", "qwen2.5:latest"))
        self.assertTrue(model_name_matches("host:5000/team/m", "host:5000/team/m:latest"))
        self.assertFalse(model_name_matches("", ""))
        self.assertFalse(OllamaClient(model="qwen2.5", base_url=self.stub.url).check_health()["model_available"])

    def test_service_unavailable(self):
        client = OllamaClient(model=MODEL, base_url=DEAD_URL)
        health = client.check_health()
        self.assertFalse(health["running"])
        self.assertIn("error", health)
        self.assertIsNone(client.check_loaded()["loaded"])

    def category_when_urlopen_raises(self, error: BaseException) -> str:
        with mock.patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(OllamaError) as caught:
                self.client().chat(HI)
        return caught.exception.category

    def test_socket_timeout_is_categorised(self):
        self.assertEqual(self.category_when_urlopen_raises(socket.timeout("timed out")), "timeout")

    def test_urlerror_wrapping_socket_timeout_is_categorised(self):
        error = urllib.error.URLError(socket.timeout("timed out"))
        self.assertEqual(self.category_when_urlopen_raises(error), "timeout")

    def test_refused_connection_is_not_a_timeout(self):
        error = urllib.error.URLError(ConnectionRefusedError(61, "Connection refused"))
        self.assertEqual(self.category_when_urlopen_raises(error), "unavailable")

    def test_real_read_timeout_is_categorised(self):
        self.stub.delay = 2.0
        with self.assertRaises(OllamaError) as caught:
            self.client(timeout_seconds=1).chat(HI)
        self.assertEqual(caught.exception.category, "timeout")


class TestHealthContract(StubCase):
    def test_untested_model_is_not_ready(self):
        report = self.runtime().health()
        self.assertEqual((report["reachable"], report["installed"], report["loaded"]), (True, True, False))
        self.assertEqual(report["inference"]["status"], "not_tested")
        self.assertIsNone(report["inference_successful"])
        self.assertIsNone(report["last_successful_inference_at"])
        self.assertIsNone(report["last_error"])
        self.assertEqual(report["readiness"], "inference_not_tested")
        self.assertEqual(self.stub.chat_requests, [])

    def test_unreachable_leaves_the_rest_unknown(self):
        report = self.runtime(DEAD_URL).health()
        self.assertEqual((report["reachable"], report["installed"], report["loaded"]), (False, None, None))
        self.assertEqual(report["readiness"], "unreachable")
        self.assertEqual(report["last_error"]["category"], "unavailable")

    def test_unknown_loaded_state_is_not_false(self):
        self.stub.ps_status = 500
        report = self.runtime().health()
        self.assertIsNone(report["loaded"])
        self.assertEqual(report["last_error"]["category"], "loaded_unknown")

    def test_successful_inference_makes_the_model_ready(self):
        runtime = self.runtime()
        result = runtime.run_inference_test()
        self.assertEqual((result["ok"], result["category"], result["error"]), (True, "ok", None))
        self.assertTrue(result["checked_at"])
        report = runtime.health()
        self.assertEqual((report["readiness"], report["inference_successful"]), ("ready", True))
        self.assertEqual(report["last_successful_inference_at"], result["checked_at"])
        self.assertEqual(len(self.stub.chat_requests), 1)
        self.assertEqual(self.stub.chat_requests[0]["options"]["num_predict"], 8)

    def test_failed_inference(self):
        runtime = self.runtime()
        for status, reply in ((500, "OK"), (200, "   ")):
            self.stub.chat_status, self.stub.reply = status, reply
            result = runtime.run_inference_test()
            self.assertEqual((result["ok"], result["category"]), (False, "inference_failed"))
            self.assertTrue(result["error"])
        report = runtime.health()
        self.assertEqual((report["readiness"], report["inference_successful"]), ("inference_failed", False))
        self.assertEqual(report["last_error"]["category"], "inference_failed")

    def test_inference_timeout(self):
        runtime = self.runtime()
        runtime.saved["timeout"] = 1  # below the accepted minimum, to keep the test quick
        self.stub.delay = 2.0
        result = runtime.run_inference_test()
        self.assertEqual((result["ok"], result["category"]), (False, "timeout"))
        self.assertEqual(runtime.health()["inference"]["category"], "timeout")

    def test_missing_model_is_reported_without_inference(self):
        self.stub.installed = []
        runtime = self.runtime()
        self.assertEqual(runtime.run_inference_test()["category"], "model_unavailable")
        report = runtime.health()
        self.assertEqual((report["installed"], report["readiness"]), (False, "model_missing"))
        self.assertEqual(self.stub.chat_requests, [])

    def test_unreachable_service_test(self):
        self.assertEqual(self.runtime(DEAD_URL).run_inference_test()["category"], "unavailable")

    def test_old_success_goes_stale(self):
        runtime = self.runtime()
        runtime.run_inference_test()
        runtime._last_test["checked_at"] = (datetime.now(tz=timezone.utc) - timedelta(minutes=6)).isoformat()
        report = runtime.health()
        self.assertEqual((report["readiness"], report["inference"]["status"]), ("inference_stale", "stale"))
        self.assertIsNone(report["inference_successful"])

    def test_success_does_not_outlive_the_service_or_the_model(self):
        runtime = self.runtime()
        runtime.run_inference_test()
        self.stub.installed = []
        self.assertEqual(runtime.health()["readiness"], "model_missing")
        runtime.overrides["base_url"] = DEAD_URL
        report = runtime.health()
        self.assertEqual((report["readiness"], report["inference"]["status"]), ("unreachable", "not_tested"))
        self.assertIsNone(report["last_successful_inference_at"])

    def test_last_success_is_kept_after_a_later_failure(self):
        runtime = self.runtime()
        first = runtime.run_inference_test()
        self.stub.chat_status = 500
        runtime.run_inference_test()
        report = runtime.health()
        self.assertEqual(report["readiness"], "inference_failed")
        self.assertEqual(report["last_successful_inference_at"], first["checked_at"])

    def test_only_one_inference_test_at_a_time(self):
        runtime = self.runtime()
        runtime._test_lock.acquire()
        self.addCleanup(runtime._test_lock.release)
        with self.assertRaises(InferenceTestBusy):
            runtime.run_inference_test()


class ServerCase(StubCase):
    """The real HTTP server on a temporary workspace and database."""

    def start(self, **options):
        state = WebAppState(workspace_dir=str(self.tmp / "workspace"),
                            output_dir=str(self.tmp / "output"), **options)
        server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(state))
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port = server.server_address[1]
        return state

    def request(self, method, path, body=None, token=None):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=30)
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Cookie"] = token
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        response = connection.getresponse()
        self.answer = response
        payload = json.loads(response.read().decode("utf-8") or "{}")
        connection.close()
        return response.status, payload

    def login(self, email, password):
        status, payload = self.request("POST", "/api/auth/login", {"email": email, "password": password})
        self.assertEqual(status, 200)
        return signin.from_answer(self.answer)

    def admin(self):
        return self.login("admin@genesisai.local", "Admin@1234")


class TestHealthRoutes(ServerCase):
    def setUp(self):
        super().setUp()
        self.start(base_url=self.stub.url)
        self.token = self.admin()

    def test_health_endpoints_agree(self):
        self.stub.in_memory = [MODEL]
        self.assertEqual(self.request("POST", "/api/admin/model/test", {}, self.token)[0], 200)
        _, full = self.request("GET", "/api/health", token=self.token)
        _, short = self.request("GET", "/api/model/status", token=self.token)
        for key in ("reachable", "installed", "loaded", "inference", "inference_successful",
                    "last_successful_inference_at", "readiness", "configured_model"):
            self.assertEqual(full[key], short[key], key)
        self.assertEqual(full["readiness"], "ready")
        for key in ("workspace", "output_dir", "datasets", "model_available", "running"):
            self.assertIn(key, full)

    def test_page_refreshes_never_run_inference(self):
        for _ in range(3):
            for path in ("/api/health", "/api/model/status", "/api/admin/model",
                         "/api/admin/health", "/api/dashboard"):
                self.assertEqual(self.request("GET", path, token=self.token)[0], 200, path)
        self.assertEqual(self.stub.chat_requests, [])
        self.request("POST", "/api/admin/model/test", {}, self.token)
        self.assertEqual(len(self.stub.chat_requests), 1)

    def test_failed_test_returns_a_structured_result(self):
        self.stub.chat_status = 500
        status, result = self.request("POST", "/api/admin/model/test", {}, self.token)
        self.assertEqual(status, 200)
        self.assertEqual((result["ok"], result["category"]), (False, "inference_failed"))
        self.assertTrue(result["error"])
        self.assertTrue(result["checked_at"])

    def test_the_audit_log_holds_no_prompt_or_reply(self):
        self.stub.reply = "SENSITIVE-REPLY"
        self.request("POST", "/api/admin/model/test", {}, self.token)
        database = b"".join(p.read_bytes() for p in (self.tmp / "output").rglob("*")
                            if p.is_file() and ("sqlite" in p.name or p.suffix == ".db"))
        self.assertIn(b"model_inference_tested", database)
        self.assertNotIn(b"SENSITIVE-REPLY", database)
        self.assertNotIn(b"Reply with the single word", database)

    def test_access_control(self):
        auditor = self.login("auditor@genesisai.local", "Auditor@1234")
        client = self.login("client.acme@acme.local", "Client@1234")
        self.assertEqual(self.request("GET", "/api/model/status")[0], 401)
        self.assertEqual(self.request("GET", "/api/model/status", token=client)[0], 403)
        status, report = self.request("GET", "/api/model/status", token=auditor)
        self.assertEqual(status, 200)
        for key in ("base_url", "models", "last_error", "workspace", "output_dir"):
            self.assertNotIn(key, report)
        for token, expected in ((None, 401), (client, 403), (auditor, 403)):
            self.assertEqual(self.request("POST", "/api/admin/model/test", {}, token)[0], expected)
        self.assertEqual(self.stub.chat_requests, [])


class TestSettingsPersistence(ServerCase):
    SETTINGS = {"model": "llama3.2:1b", "num_ctx": 8192, "timeout": 60, "keep_alive": "30s", "max_steps": 7}

    def assert_active(self, state, expected):
        client = state.agent.client
        self.assertEqual((state.model, client.model), (expected["model"], expected["model"]))
        self.assertEqual((client.num_ctx, client.timeout_seconds, client.keep_alive),
                         (expected["num_ctx"], expected["timeout"], expected["keep_alive"]))
        self.assertEqual(state.agent.max_steps, expected["max_steps"])
        self.assertEqual((state.engagement_assistant.model, state.engagement_assistant.base_url),
                         (expected["model"], expected["base_url"]))
        # Clients built elsewhere pick up the same request options.
        other = OllamaClient()
        self.assertEqual((other.num_ctx, other.timeout_seconds, other.keep_alive),
                         (expected["num_ctx"], expected["timeout"], expected["keep_alive"]))

    def test_saved_settings_apply_now_and_after_restart(self):
        expected = {**self.SETTINGS, "base_url": self.stub.url}
        first = self.start()
        status, saved = self.request("POST", "/api/admin/model", expected, self.admin())
        self.assertEqual(status, 200, saved)
        self.assertEqual(saved["differences"], [])
        self.assert_active(first, expected)

        set_runtime_options()  # as in a fresh process
        second = self.start()
        self.assert_active(second, expected)
        _, settings = self.request("GET", "/api/admin/model", token=self.admin())
        self.assertEqual(settings["saved"], expected)
        self.assertEqual(settings["active"], expected)
        self.assertEqual(settings["sources"]["model"], "saved")

    def test_command_line_override_is_reported_not_hidden(self):
        ModelRuntime(self.tmp / "output" / "model_config.json").save({"model": "saved:1b"})
        state = self.start(model="cli:2b", base_url=self.stub.url)
        self.assertEqual(state.agent.client.model, "cli:2b")
        _, settings = self.request("GET", "/api/admin/model", token=self.admin())
        self.assertEqual((settings["model"], settings["active"]["model"]), ("saved:1b", "cli:2b"))
        self.assertEqual([d["key"] for d in settings["differences"]], ["model"])
        self.assertEqual(settings["sources"]["model"], "command line")

    def test_invalid_or_remote_settings_are_rejected_whole(self):
        state = self.start(base_url=self.stub.url)
        token = self.admin()
        for bad in ({"base_url": "http://models.example.com:11434"}, {"base_url": "http://u:p@127.0.0.1"},
                    {"timeout": 0}, {"num_ctx": "large"}, {"keep_alive": "soon"}):
            status, payload = self.request("POST", "/api/admin/model", {"model": "new:1b", **bad}, token)
            self.assertEqual(status, 400, (bad, payload))
        self.assertFalse((self.tmp / "output" / "model_config.json").exists())
        self.assertEqual(state.agent.client.model, MODEL)

    def test_unreadable_saved_settings_are_reported(self):
        path = self.tmp / "model_config.json"
        path.write_text("{ not json", encoding="utf-8")
        settings = ModelRuntime(path).settings()
        self.assertEqual((settings["saved"], settings["active"]["model"]), ({}, MODEL))
        self.assertTrue(settings["load_error"])


class TestRealInference(unittest.TestCase):
    def test_successful_real_inference(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = ModelRuntime(Path(tmp) / "model_config.json")
            runtime.saved["timeout"] = 120
            report = runtime.health()
            if not (report["reachable"] and report["installed"]):
                self.skipTest("Ollama with the configured model is not running")
            result = runtime.run_inference_test()
            self.assertTrue(result["ok"], result)
            after = runtime.health()
            self.assertEqual((after["readiness"], after["loaded"]), ("ready", True))


HARNESS = r"""
const calls = [];
const API = {
  health: async () => { calls.push('health'); return { ok: true, data: PAYLOADS.ready }; },
  modelStatus: async () => { calls.push('modelStatus'); return { ok: true, data: PAYLOADS.ready }; },
};
const Store = { health: null, canUseLegacyWorkspace: false, isAuditor: false, STORE_METHODS };
STATUS_SOURCE
const view = (res, extra) => {
  Store.setHealthFrom(res);
  if (Store.health && extra) Object.assign(Store.health, extra);
  const s = runtimeStatus(Store.health, Date.now());
  return { readiness: s.readiness, ready: s.ready, service: s.service.text, installed: s.installed.text,
    loaded: s.loaded.text, inference: s.inference.text, tone: s.headline.tone,
    chip: s.chip.text, chipTone: s.chip.tone, error: s.error };
};
(async () => {
  const out = { views: {}, routing: {} };
  for (const [name, data] of Object.entries(PAYLOADS)) out.views[name] = view({ ok: !data.error, data });
  const ready = PAYLOADS.ready;
  out.views.old_fetch = view({ ok: true, data: ready }, { fetched_at: Date.now() - 3600000 });
  out.views.aged_test = view({ ok: true, data: { ...ready,
    inference: { ...ready.inference, checked_at: new Date(Date.now() - 3600000).toISOString() } } });
  out.views.contradiction = view({ ok: true, data: { ...ready, installed: false } });
  out.views.legacy_shape = view({ ok: true, data: { running: true, model_available: true } });
  out.views.request_failed = view({ ok: false, data: { error: 'Server error' } });
  for (const [role, legacy, auditor] of [['admin', true, false], ['auditor', false, true], ['client', false, false]]) {
    calls.length = 0;
    Object.assign(Store, { canUseLegacyWorkspace: legacy, isAuditor: auditor, health: null });
    await Store.refreshHealth();
    out.routing[role] = { calls: [...calls], hasStatus: Store.health !== null };
  }
  console.log(JSON.stringify(out));
})();
"""


@unittest.skipUnless(shutil.which("node"), "Node is required to run the interface logic")
class TestInterfaceStatus(unittest.TestCase):
    """Real server payloads in, the words on screen out."""

    @classmethod
    def setUpClass(cls):
        cls.source = INDEX.read_text(encoding="utf-8")
        case = StubCase()
        case.setUp()
        try:
            stub, payloads = case.stub, {}
            runtime = case.runtime()
            payloads["untested"] = runtime.health()
            runtime.run_inference_test()
            stub.in_memory = [MODEL]
            payloads["ready"] = runtime.health()
            stub.chat_status = 500
            runtime.run_inference_test()
            payloads["failed"] = runtime.health()
            stub.chat_status, stub.delay = 200, 2.0
            runtime.saved["timeout"] = 1
            runtime.run_inference_test()
            payloads["timeout"] = runtime.health()
            stub.delay, stub.ps_status = 0.0, 404
            payloads["loaded_unknown"] = case.runtime().health()
            stub.installed = []
            payloads["missing"] = case.runtime().health()
            payloads["unreachable"] = case.runtime(DEAD_URL).health()
        finally:
            case.doCleanups()

        def between(start, end):
            begin = cls.source.index(start)
            return cls.source[begin:cls.source.index(end, begin)]

        script = "const PAYLOADS = " + json.dumps(payloads) + ";\n" + HARNESS.replace(
            "STORE_METHODS", between("  setHealth(raw) {", "  async boot() {")
        ).replace(
            "STATUS_SOURCE", between("const RUNTIME_STALE_MS", "function renderTopbarRight()")
        )
        done = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=60)
        if done.returncode != 0:
            raise AssertionError(done.stderr)
        output = json.loads(done.stdout)
        cls.views, cls.routing = output["views"], output["routing"]

    def facts(self, name):
        v = self.views[name]
        return v["service"], v["installed"], v["loaded"], v["inference"], v["chip"]

    def test_each_server_state_is_worded_accurately(self):
        expected = {
            "untested": ("Reachable", "Installed", "Not loaded", "Not tested", "Model not tested"),
            "ready": ("Reachable", "Installed", "Loaded", "Succeeded", "Model ready"),
            "failed": ("Reachable", "Installed", "Loaded", "Failed", "Inference failed"),
            "timeout": ("Reachable", "Installed", "Loaded", "Timed out", "Inference failed"),
            "loaded_unknown": ("Reachable", "Installed", "Unknown", "Not tested", "Model not tested"),
            "missing": ("Reachable", "Not installed", "Unknown", "Not tested", "Model not installed"),
            "unreachable": ("Not reachable", "Unknown", "Unknown", "Not tested", "Ollama unreachable"),
        }
        for name, facts in expected.items():
            self.assertEqual(self.facts(name), facts, name)
        self.assertIn("Connect", self.views["unreachable"]["error"])

    def test_only_a_recent_successful_inference_is_green(self):
        green = [n for n, v in self.views.items() if v["ready"] or "ok" in (v["tone"], v["chipTone"])]
        self.assertEqual(green, ["ready"])

    def test_stale_or_malformed_status_is_never_current(self):
        self.assertEqual(self.views["aged_test"]["chip"], "Test out of date")
        for name in ("old_fetch", "legacy_shape", "request_failed"):
            self.assertEqual(self.views[name]["chip"], "Model status unknown", name)
        self.assertFalse(self.views["contradiction"]["ready"])

    def test_each_role_fetches_only_what_it_may_see(self):
        self.assertEqual(self.routing["admin"], {"calls": ["health"], "hasStatus": True})
        self.assertEqual(self.routing["auditor"], {"calls": ["modelStatus"], "hasStatus": True})
        self.assertEqual(self.routing["client"], {"calls": [], "hasStatus": False})

    def test_dashboard_and_processing_health_use_the_same_status(self):
        def screen(start, length=4000):
            begin = self.source.index(start)
            return self.source[begin:begin + length]

        self.assertIn("{ label: 'Local model', value: runtimeStatus(Store.health).chip.text,", self.source)
        processing = screen("title: 'Processing health', sub:", 900)
        self.assertIn("const model = runtimeStatus(Store.health).chip;", processing)
        self.assertIn("{ l: 'Local model', v: model.text, tone: model.tone }", processing)
        self.assertIn("['Model status', runtimeStatus(Store.health).chip.text,", self.source)

    def test_no_indicator_derives_its_own_status(self):
        self.assertNotRegex(self.source, r"\.model_available|\.model_loaded")
        self.assertEqual(self.source.count("ollama_available"), 2)  # both inside setHealth
        self.assertNotRegex(self.source, r"'Offline'|\? 'Ready'")

    def test_inference_is_started_only_by_the_button(self):
        self.assertEqual(self.source.count("API.testModel()"), 1)
        self.assertIn("status.querySelector('[data-test]').onclick", self.source)


if __name__ == "__main__":
    unittest.main()
