"""Localhost HTTP + SSE server connecting the Claude-Code-style Web UI to AuditAgent."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import queue
import re
import threading
import time
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from audit_agent.agent.audit_trail import AuditTrailLogger
from audit_agent.agent.harness2_clarity import Harness2ClarityEngine
from audit_agent.agent.engagement_assistant import EngagementAssistantService, ScopedAssistantError
from audit_agent.agent import context_budget, events as assistant_events
from audit_agent.agent.loop import AuditAgent, run_automated_audit
from audit_agent.agent.model_runtime import ModelRuntime
from audit_agent.agent.ollama_client import OllamaError, extract_tool_calls
from audit_agent.agent.prompts import AUDIT_SYSTEM_PROMPT
from audit_agent.agent.sessions import ChatSessionStore
from audit_agent.tools import formats
from audit_agent.tools.collector import collect_evidence
from audit_agent.web.build_info import build_info
from audit_agent.web.platform_api import MAX_UPLOAD_BYTES, FileResponse, PlatformAPI, session_cookie

STATIC_DIR = Path(__file__).resolve().parent / "static"

MAX_BODY = 45 * 1024 * 1024              # one request
MAX_BODY_SIGNED_OUT = 64 * 1024          # before sign-in there is nothing to send but an address and a password


def page_policy(page: bytes) -> str:
    """What the page may load and run: its own scripts, known by their fingerprint, and nothing from anywhere else.

    Styles may stand in the page, because it sets them on single elements all over; a style cannot read or send anything here."""
    own = " ".join(f"'sha256-{base64.b64encode(hashlib.sha256(s).digest()).decode()}'" for s in re.findall(rb"<script>(.*?)</script>", page, re.S))
    return (f"default-src 'none'; script-src {own}; style-src 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; "
            "connect-src 'self'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'")


def workspace_roots(first: Path) -> tuple[Path, ...]:
    """The folders the evidence folder may be set to, with everything below them: the one the program was started with, and
    those in GENESIS_WORKSPACE_ROOTS (separated as in PATH). Only who starts the program can add one, not a page."""
    more = [Path(p).expanduser().resolve() for p in os.environ.get("GENESIS_WORKSPACE_ROOTS", "").split(os.pathsep) if p.strip()]
    return (first, *more)


class WebAppState:
    """Shared thread-safe state for the local web server."""

    def __init__(
        self,
        model: str | None = None,
        base_url: str | None = None,
        workspace_dir: str = "./sample_audit_data",
        output_dir: str = "./audit_output",
    ) -> None:
        self.workspace_dir = Path(workspace_dir).expanduser().resolve()
        self.workspace_roots = workspace_roots(self.workspace_dir)
        self.output_dir = Path(output_dir).expanduser().resolve()
        self.workspace_dir.mkdir(parents=True, exist_ok=True)
        self.output_dir.mkdir(parents=True, exist_ok=True)

        # Saved administrator settings, with explicit arguments taking priority.
        self.model_runtime = ModelRuntime(self.output_dir / "model_config.json",
                                          cli_model=model, cli_base_url=base_url)
        model = self.model_runtime.active["model"]
        base_url = self.model_runtime.active["base_url"]
        self.model = model
        self.base_url = base_url

        self.lock = threading.Lock()
        self.clarity = Harness2ClarityEngine(
            self.output_dir / "EXPERIENCE.md",
            knowledge_dir=self.output_dir.parent / "knowledge_base",
            knowledge_db_path=self.output_dir / "knowledge.sqlite3",
        )
        self.sessions = ChatSessionStore(self.output_dir / "conversations")
        existing = self.sessions.list_sessions()
        self.current_session = (
            self.sessions.load_session(existing[0]["id"]) if existing else None
        ) or self.sessions.create_session()
        self.agent = AuditAgent(
            model=model,
            base_url=base_url,
            workspace_dir=self.workspace_dir,
            trail_path=self.output_dir / "audit_trail.jsonl",
            on_step=lambda _: None,
        )
        if self.current_session.get("llm_messages"):
            self.agent.messages = list(self.current_session["llm_messages"])

        # Role-aware platform surface (auth, engagements, evidence, exceptions,
        # workpapers, administration, client portal). If it cannot start, the
        # local workspace routes keep working and the UI stays in local mode.
        try:
            self.platform: PlatformAPI | None = PlatformAPI(self.output_dir, app_state=self)
        except Exception as exc:  # pragma: no cover - defensive
            self.platform = None
            print(f"[GenesisAI] Platform API unavailable: {exc}")
        self.engagement_assistant: EngagementAssistantService | None = None
        if self.platform:
            try:
                self.engagement_assistant = EngagementAssistantService(
                    self.platform, self.output_dir, model=model, base_url=base_url,
                )
            except Exception as exc:  # pragma: no cover - defensive
                print(f"[GenesisAI] Engagement assistant unavailable: {exc}")
        self.model_runtime.apply(self)


def _run_fast_fallback(
    agent: AuditAgent,
    brief: dict[str, Any],
    prompt: str,
    emit: Any,
    record_tool: Any,
) -> str | None:
    """Deterministic fast-path for clear reconciliation/audit tasks (or when Ollama times out)."""
    rec_tools = brief.get("recommended_tools", [])
    targets = brief.get("target_files", [])

    if "multi_pass_reconcile" in rec_tools and len(targets) >= 2:
        def role_for(name: str) -> str:
            value = name.lower().replace("_", " ").replace("-", " ")
            if re.search(r"purchase|pur\s*(?:reg|book)|supplier invoice", value): return "purchase_register"
            if re.search(r"vendor|supplier|party\s*master|creditor\s*master", value): return "vendor_master"
            if re.search(r"bank\s*book|cash\s*book|ledger", value): return "book"
            if re.search(r"bank\s*statement|statement|\bstmt\b|bank\s*txn", value): return "bank"
            return ""

        picked: dict[str, str] = {}
        for name in targets:
            role = role_for(name)
            if role and role not in picked:
                picked[role] = name
        if "book" not in picked or "bank" not in picked:
            # Preserve the established two-file flow when names are ambiguous.
            first, second = targets[0], targets[1]
            if "statement" in first.lower() and "book" in second.lower(): first, second = second, first
            picked.setdefault("book", first)
            picked.setdefault("bank", second if second != picked["book"] else next((x for x in targets if x != first), second))
        left_f, right_f = picked["book"], picked["bank"]
        args = {"left_dataset": left_f, "right_dataset": right_f, "export_excel": True}
        if picked.get("vendor_master") and picked["vendor_master"] not in {left_f, right_f}:
            args["vendor_master_dataset"] = picked["vendor_master"]
        if picked.get("purchase_register") and picked["purchase_register"] not in {left_f, right_f}:
            args["purchase_register_dataset"] = picked["purchase_register"]
        client = re.search(r"(?im)^\s*client(?:\s*/\s*entity)?(?:\s+name)?\s*:\s*(.+?)\s*$", prompt)
        if client:
            args["client_name"] = client.group(1).strip()
        emit("tool_start", {"step": 1, "tool": "multi_pass_reconcile", "arguments": args})
        res = agent.registry.execute("multi_pass_reconcile", args)
        record_tool(1, "multi_pass_reconcile", args, res)
        if res.get("ok"):
            s = res["data"].get("summary", {})
            xl = res["data"].get("excel_workpaper", {})
            return (
                f"### Reconciliation Complete (`{left_f}` vs `{right_f}`)\n\n"
                f"- **Total Book Rows:** {s.get('total_left', 0)}\n"
                f"- **Total Bank Rows:** {s.get('total_right', 0)}\n"
                f"- **Exact Ref + Date + Amount Matches:** {s.get('reference_exact_matches', 0)}\n"
                f"- **Date + Amount Matches (Ref differs):** {s.get('matched_by_date_and_amount', 0)}\n"
                f"- **Amount-Only Candidates for Review:** {s.get('amount_only_candidate_pairs', 0)}\n"
                f"- **Amount Mismatches (Exceptions):** {s.get('amount_mismatches', 0)}\n"
                f"- **Grouped Same-Day Totals (allocation review):** {s.get('grouped_date_total_matches', 0)} groups "
                f"covering {s.get('grouped_left_rows', 0)} book rows and {s.get('grouped_right_rows', 0)} bank rows\n"
                f"- **Pending Review Queries:** {s.get('review_candidate_pairs', 0)}\n"
                f"- **Not Found in Bank (Book only):** {s.get('unmatched_left', 0)}\n"
                f"- **Not Found in Book (Bank only):** {s.get('unmatched_right', 0)}\n\n"
                f"- **Source Net Movement Variance:** {s.get('signed_total_variance', 0)}\n"
                f"- **Opening / Closing Balance Variances:** {s.get('opening_balance_variance', 'N/A')} / "
                f"{s.get('closing_balance_variance', 'N/A')}\n\n"
                f"**Excel Workpaper:** `{xl.get('filename', '')}` (click **Download File** above)."
                + (f"\n\n**PowerPoint Report:** `{res['data'].get('powerpoint_report', {}).get('filename', '')}` (also available in Generated files)."
                   if res["data"].get("powerpoint_report", {}).get("filename") else "")
            )
    return None


def _stream_agent_turn(
    state: WebAppState, prompt: str, attached_files: list[str], emit: Any,
    engagement_id: str | None = None, platform_user: dict[str, Any] | None = None,
) -> None:
    """Run one AuditAgent turn while emitting live SSE events and persisting chat history."""
    stream = assistant_events.EventStream(emit)
    emit = lambda name, data: stream.publish(name, data)
    scoped_user = None
    if engagement_id:
        platform = state.platform
        if not platform or not isinstance(platform_user, dict) or not platform_user.get("id"):
            raise PermissionError("Authenticated platform user context is required for engagement chat.")
        # Re-read the principal so a stale, inactive, or fabricated user dict
        # cannot be used to open an engagement-scoped tool context.
        scoped_user = platform.db.get_user_by_id(str(platform_user["id"]))
        if (not scoped_user or not scoped_user.get("is_active")
                # This turn uses process-wide files, tools, registry caches and
                # session state. Until a truly isolated scoped assistant exists,
                # only ADMIN may enter this legacy execution context.
                or scoped_user.get("role") != "ADMIN"
                or not platform.db.get_engagement(engagement_id)
                or not platform.auth.can_access_engagement(scoped_user, engagement_id)):
            raise PermissionError("You do not have valid access to this engagement.")

    with state.lock:
        agent = state.agent
        session = state.current_session
        agent.registry.workspace_dir = state.workspace_dir
        agent.registry.file_aliases = {}
        ev = collect_evidence(str(state.workspace_dir), recursive=True, include_hashes=False)
        available = [f["name"] for f in ev.get("files", [])]
        if engagement_id and state.platform:
            evidence = state.platform.evidence.list_evidence(engagement_id, scoped_user)
            for item in evidence:
                if item.get("processing_status") == "RETIRED":
                    continue
                filename = str(item.get("original_filename") or "")
                stored_path = str(item.get("stored_path") or "")
                if not filename or not stored_path:
                    continue
                available.append(filename)
                agent.registry.file_aliases.setdefault(filename, stored_path)
                stem = Path(stored_path).stem
                for cached in (stem, f"{stem}_clean"):
                    agent.registry.datasets.pop(cached, None)
                    agent.registry.dataset_metadata.pop(cached, None)
        brief = state.clarity.clarify_prompt(
            raw_prompt=prompt,
            workspace_dir=state.workspace_dir,
            available_files=available,
            attached_files=attached_files,
            engagement_id=engagement_id,
        )
        if session.get("title", "New Audit Chat") == "New Audit Chat":
            session["title"] = prompt.strip()[:48] + ("..." if len(prompt.strip()) > 48 else "")

        def _persist() -> None:
            session["llm_messages"] = list(agent.messages)
            state.sessions.save_session(session)

        def _record_tool(step: int, name: str, args: dict[str, Any], result: dict[str, Any]) -> None:
            agent.trail.log("tool_call", {"step": step, "tool": name, "arguments": args, "ok": result.get("ok")})
            tr_payload = assistant_events.tool_result(step, name, args, result)
            tr_payload["datasets"] = {k: len(v) for k, v in agent.registry.datasets.items()}
            session["ui_events"].append({"type": "tool", **tr_payload})
            _persist()
            emit("tool_result", tr_payload)

        session["ui_events"].append({"type": "user", "prompt": prompt, "attached_files": attached_files})
        clarity_data = {
            "target_files": brief["target_files"],
            "recommended_tools": brief["recommended_tools"],
            "lessons_applied": brief["lessons_applied"],
            "rag_sources": brief.get("rag_sources", []),
        }
        session["ui_events"].append({"type": "clarity", **clarity_data})
        _persist()
        emit("clarity", clarity_data)
        full_prompt = brief["structured_prompt"]

        agent.messages.append({"role": "user", "content": full_prompt})
        agent.trail.log("user_prompt", {"content": prompt, "attached_files": attached_files, "source": "web_ui"})

        # Fast deterministic path for 2-file reconciliation so it never stalls on 3B inference
        fast_answer = _run_fast_fallback(agent, brief, prompt, emit, _record_tool)
        if fast_answer is not None:
            agent.messages.append({"role": "assistant", "content": fast_answer})
            session["ui_events"].append({"type": "final", "content": fast_answer})
            _persist()
            emit("final", {"content": fast_answer, "datasets": {k: len(v) for k, v in agent.registry.datasets.items()}})
            return

        tools = agent.registry.ollama_tools()
        for step in range(1, agent.max_steps + 1):
            emit("status", {"step": step, "message": f"Thinking (step {step})...", "phase": "model"})
            try:
                response, _ = context_budget.budgeted_chat(agent.client, agent.messages, tools)
            except OllamaError as exc:
                err_msg = (
                    f"Ollama timed out or was unavailable (`{exc}`). "
                    "Tip: Use **Run Auto-Audit** or attach 2 files for instant local reconciliation."
                )
                session["ui_events"].append({"type": "final", "content": err_msg})
                _persist()
                emit("final", {"content": err_msg})
                return

            message = response.get("message", {})
            tool_calls = extract_tool_calls(response)

            if not tool_calls:
                answer = (message.get("content") or "").strip()
                agent.messages.append({"role": "assistant", "content": answer})
                agent.trail.log("assistant_final", {"step": step, "content": answer, "source": "web_ui"})
                session["ui_events"].append({"type": "final", "content": answer})
                _persist()
                emit(
                    "final",
                    {
                        "content": answer,
                        "datasets": {k: len(v) for k, v in agent.registry.datasets.items()},
                    },
                )
                return

            agent.messages.append(
                {
                    "role": "assistant",
                    "content": message.get("content") or "",
                    "tool_calls": [
                        {"type": "function", "function": {"name": tc["name"], "arguments": tc["arguments"]}}
                        for tc in tool_calls
                    ],
                }
            )

            for tc in tool_calls:
                name = tc["name"]
                args = tc["arguments"]
                emit("tool_start", {"step": step, "tool": name, "arguments": args})
                result = agent.registry.execute(name, args)
                _record_tool(step, name, args, result)
                window = int(getattr(agent.client, "num_ctx", 4096))
                content, _ = context_budget.fit_json(result, context_budget.input_budget(window) // 2)
                agent.messages.append({"role": "tool", "name": name, "content": content})

        _persist()
        emit("final", {"content": "Reached maximum reasoning steps. Review the Audit Trail for details."})


def make_handler(state: WebAppState) -> type[BaseHTTPRequestHandler]:
    """Create a request handler bound to `state`."""

    class AuditWebHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal output clean; errors still print via stderr if needed
            pass

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK,
                       extra_headers: list[tuple[str, str]] | None = None) -> None:
            body = json.dumps(payload, default=str).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            for name, value in (extra_headers or []):
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)

        def _read_body(self) -> bytes | None:
            """Read the request body once and keep it. None: it was refused, and the answer is sent.

            The connection is keep-alive, so every POST must consume its body
            even when the reply is an error; an unread body is otherwise parsed
            as the start of the next request. A refused body is never read into
            memory, so the connection is closed after it.
            """
            cached = getattr(self, "_body_cache", None)
            if cached is None:
                said = (self.headers.get("Content-Length") or "0").strip()
                if self.headers.get("Transfer-Encoding") or not (said.isascii() and said.isdigit()):
                    self._refuse_body(HTTPStatus.LENGTH_REQUIRED, "The request does not say how long it is.")
                    return None
                length = int(said) if len(said) < 16 else MAX_BODY + 1
                if length > MAX_BODY:
                    self._refuse_body(HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                                             f"This is too large to send. A file can have up to {MAX_UPLOAD_BYTES // 1048576} MB.")
                    return None
                if length > MAX_BODY_SIGNED_OUT and state.platform and not state.platform.current_user(self.headers):
                    self._refuse_body(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "Sign in before sending anything this large.")
                    return None
                cached = self.rfile.read(length) if length > 0 else b""
                self._body_cache = cached
            return cached

        def _refuse_body(self, status: HTTPStatus, message: str) -> None:
            self.close_connection = True
            self._send_json({"error": message}, status, [("Connection", "close")])
            # A browser shows the answer only when its sending is not cut off, so take what comes for a moment and drop it.
            try:
                self.connection.settimeout(0.5)
                until, left = time.monotonic() + 3, 2 * MAX_BODY
                while left > 0 and time.monotonic() < until and (got := self.rfile.read1(65536)):
                    left -= len(got)
            except OSError:
                pass

        def _from_another_page(self) -> bool:
            """A page of another address asked for a change. The browser sends the session cookie along to every port of this
            computer, so where the request comes from is looked at. True: refused, and the answer is sent."""
            origin = self.headers.get("Origin")
            if not origin or origin.partition("://")[2].lower() == (self.headers.get("Host") or "").lower():
                return False
            self.close_connection = True
            self._send_json({"error": "This request came from another page."}, HTTPStatus.FORBIDDEN, [("Connection", "close")])
            return True

        def _read_json(self) -> dict[str, Any]:
            raw = self._read_body()
            if not raw:            # nothing was sent, or it was refused before
                return {}
            try:
                return json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return {}

        def _send_file(self, response: FileResponse) -> None:
            data = response.path.read_bytes()
            self.send_response(HTTPStatus.OK)
            safe_name = re.sub(r'[\r\n"\\]+', "_", response.filename)
            self.send_header("Content-Type", getattr(response, "content_type", "application/octet-stream"))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Disposition", f'attachment; filename="{safe_name}"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _platform(self, method: str, parsed: Any, body: Any) -> bool:
            """Give the platform API first refusal. True when it answered."""
            api = getattr(state, "platform", None)
            if api is None:
                return False
            result = api.handle(
                method, parsed.path, urllib.parse.parse_qs(parsed.query), body, self.headers, self.client_address[0]
            )
            if result is None:
                return False
            if isinstance(result, FileResponse):
                self._send_file(result)
                return True
            status, payload = result
            headers: list[tuple[str, str]] = []
            if isinstance(payload, dict):
                token = payload.pop("_set_cookie", None)
                if token:
                    headers.append((
                        "Set-Cookie",
                        f"{session_cookie(self.headers)}={token}; Path=/; HttpOnly; SameSite=Strict; Max-Age=86400",
                    ))
                if payload.pop("_clear_cookie", None):
                    headers.append(("Set-Cookie", f"{session_cookie(self.headers)}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"))
                wait = payload.pop("_retry_after", None)
                if wait:
                    headers.append(("Retry-After", str(wait)))
            self._send_json(payload, status, headers)
            return True

        def _knowledge_access(self, engagement_id: str | None = None) -> bool:
            """Require an audit-team session for knowledge governed by the platform UI."""
            platform = state.platform
            if platform is None:  # standalone local workspace mode
                return True
            user = platform.current_user(self.headers)
            if not user:
                self._send_json({"error": "Sign in to access the knowledge register."}, HTTPStatus.UNAUTHORIZED)
                return False
            if user.get("role") not in {"ADMIN", "AUDITOR"}:
                self._send_json({"error": "Knowledge governance is restricted to the audit team."}, HTTPStatus.FORBIDDEN)
                return False
            if engagement_id and (not platform.db.get_engagement(engagement_id)
                                   or not platform.auth.can_access_engagement(user, engagement_id)):
                self._send_json({"error": "You do not have access to this engagement's knowledge."}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _signed_in(self) -> str:
            """Who is asking, by the id of the account; empty in the standalone local workspace, which knows no accounts."""
            user = state.platform.current_user(self.headers) if state.platform else None
            return str(user["id"]) if user else ""

        def _authorize_local_fallback(self, path: str) -> bool:
            """Protect the legacy global workspace routes when platform auth is enabled."""
            platform = state.platform
            if platform is None:
                return True
            knowledge_route = path == "/api/knowledge" or path.startswith("/api/knowledge/")
            local_routes = {
                "/api/health", "/api/evidence", "/api/trail", "/api/reports", "/api/report",
                "/api/download", "/api/dataset", "/api/sessions", "/api/session", "/api/reset",
                "/api/sessions/new", "/api/sessions/delete", "/api/workspace", "/api/evidence/delete",
                "/api/upload", "/api/auto-audit", "/api/chat",
            }
            if not knowledge_route and path not in local_routes:
                return True
            user = platform.current_user(self.headers)
            if not user:
                self._send_json({"error": "Sign in to use this endpoint."}, HTTPStatus.UNAUTHORIZED)
                return False
            if path in {"/api/chat", "/api/sessions", "/api/session", "/api/reset",
                        "/api/sessions/new", "/api/sessions/delete"}:
                self._send_json({
                    "error": "Platform assistant sessions must use the engagement-scoped assistant endpoints."
                }, HTTPStatus.FORBIDDEN)
                return False
            if knowledge_route:
                if user.get("role") not in {"ADMIN", "AUDITOR"}:
                    self._send_json({"error": "Knowledge governance is restricted to the audit team."}, HTTPStatus.FORBIDDEN)
                    return False
                return True
            # These fallback routes expose or mutate the process-wide local
            # workspace, reports, tool registry, and chat history. Scoped
            # auditor/client work is served by PlatformAPI routes instead.
            if user.get("role") != "ADMIN":
                self._send_json({"error": "This process-wide workspace endpoint is restricted to administrators."}, HTTPStatus.FORBIDDEN)
                return False
            return True

        def _assistant_sessions_route(self, method: str, parsed: Any, body: Any = None) -> bool:
            """Handle user- and engagement-scoped assistant session operations."""
            path = parsed.path
            collection = re.fullmatch(r"/api/engagements/([\w-]+)/assistant/sessions", path)
            single = re.fullmatch(r"/api/engagements/([\w-]+)/assistant/sessions/([^/]+)", path)
            if not collection and not single:
                return False
            if collection and method != "GET":
                self._send_json({"error": "Use a session ID to update or delete an assistant session."},
                                HTTPStatus.METHOD_NOT_ALLOWED)
                return True
            if single and method not in {"GET", "PATCH", "DELETE"}:
                self._send_json({"error": "Method not allowed for assistant sessions."}, HTTPStatus.METHOD_NOT_ALLOWED)
                return True

            platform = state.platform
            service = getattr(state, "engagement_assistant", None)
            user = platform.current_user(self.headers) if platform else None
            if not user:
                self._send_json({"error": "Sign in to use the engagement assistant."}, HTTPStatus.UNAUTHORIZED)
                return True
            if not service:
                self._send_json({"error": "Engagement assistant is unavailable."}, HTTPStatus.SERVICE_UNAVAILABLE)
                return True

            engagement_id = (collection or single).group(1)
            try:
                if collection:
                    query = urllib.parse.parse_qs(parsed.query)
                    archived_raw = (query.get("archived") or ["0"])[0].strip().lower()
                    if archived_raw in {"1", "true"}:
                        archived: bool | None = True
                    elif archived_raw in {"0", "false", ""}:
                        archived = False
                    elif archived_raw == "all":
                        archived = None
                    else:
                        raise ScopedAssistantError(400, "archived must be 0, 1, or all.")
                    search = (query.get("q") or [""])[0].strip()
                    if len(search) > 200:
                        raise ScopedAssistantError(400, "Session search text must be 200 characters or fewer.")
                    sessions = service.list_sessions(user["id"], engagement_id, archived=archived, query=search)
                    self._send_json({"sessions": sessions})
                    return True

                session_id = single.group(2)
                if method == "GET":
                    self._send_json(service.get_session(user["id"], engagement_id, session_id))
                elif method == "PATCH":
                    session = service.update_session(user["id"], engagement_id, session_id, body)
                    self._send_json({"ok": True, "session": session})
                else:
                    service.delete_session(user["id"], engagement_id, session_id)
                    self._send_json({"ok": True, "session_id": session_id})
            except ScopedAssistantError as exc:
                self._send_json({"error": exc.message}, exc.status)
            except Exception:
                self._send_json({"error": "The assistant session operation could not be completed."},
                                HTTPStatus.INTERNAL_SERVER_ERROR)
            return True

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path

            if path.startswith("/api/") and self._platform("GET", parsed, None):
                return
            if path.startswith("/api/") and not self._authorize_local_fallback(path):
                return

            if self._assistant_sessions_route("GET", parsed):
                return

            if path == "/" or path == "/index.html":
                html_path = STATIC_DIR / "index.html"
                if not html_path.exists():
                    self._send_json({"error": "index.html not found"}, HTTPStatus.NOT_FOUND)
                    return
                data = html_path.read_bytes().replace(b'"__UPLOAD_FORMATS__"', json.dumps(formats.for_page(), ensure_ascii=False).encode("utf-8"))
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Security-Policy", page_policy(data))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/server/status":
                # Safe for any caller, signed in or not: it lets a page notice that it is talking to a server running old code.
                info = build_info(getattr(state, "platform", None))
                info.pop("changed_files", None)
                self._send_json(info)
                return

            if path == "/api/health":
                health = state.model_runtime.health()
                health["workspace"] = str(state.workspace_dir)
                health["output_dir"] = str(state.output_dir)
                health["datasets"] = {k: len(v) for k, v in state.agent.registry.datasets.items()}
                health["server"] = build_info(getattr(state, "platform", None))
                self._send_json(health)
                return

            if path == "/api/evidence":
                res = collect_evidence(str(state.workspace_dir), recursive=True, include_hashes=False)
                self._send_json(res)
                return

            if path == "/api/trail":
                trail_file = state.output_dir / "audit_trail.jsonl"
                entries: list[dict[str, Any]] = []
                if trail_file.exists():
                    lines = trail_file.read_text(encoding="utf-8").splitlines()[-50:]
                    for line in reversed(lines):
                        try:
                            entries.append(json.loads(line))
                        except json.JSONDecodeError:
                            continue
                self._send_json({"entries": entries})
                return

            if path == "/api/reports":
                files = [
                    p
                    for p in state.output_dir.iterdir()
                    if p.is_file() and p.suffix.lower() in {".xlsx", ".pptx", ".pdf", ".md"}
                ]
                files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
                self._send_json({"reports": [p.name for p in files]})
                return

            if path == "/api/report":
                qs = urllib.parse.parse_qs(parsed.query)
                name = (qs.get("name") or [""])[0]
                if not name or "/" in name or "\\" in name:
                    self._send_json({"error": "Invalid report name"}, HTTPStatus.BAD_REQUEST)
                    return
                target = state.output_dir / name
                if not target.exists():
                    self._send_json({"error": "Report not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json({"name": name, "content": target.read_text(encoding="utf-8")})
                return

            if path == "/api/download":
                qs = urllib.parse.parse_qs(parsed.query)
                name = (qs.get("name") or [""])[0]
                if not name or "/" in name or "\\" in name:
                    self._send_json({"error": "Invalid filename"}, HTTPStatus.BAD_REQUEST)
                    return
                target = state.output_dir / name
                if not target.exists():
                    self._send_json({"error": "File not found"}, HTTPStatus.NOT_FOUND)
                    return
                data = target.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{name}"')
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return

            if path == "/api/dataset":
                qs = urllib.parse.parse_qs(parsed.query)
                name = (qs.get("name") or [""])[0]
                rows = state.agent.registry.datasets.get(name)
                if rows is None:
                    self._send_json({"error": f"Dataset not found: {name}"}, HTTPStatus.NOT_FOUND)
                    return
                cols = list(rows[0].keys()) if rows else []
                self._send_json({"name": name, "row_count": len(rows), "columns": cols, "sample_rows": rows[:10]})
                return

            if path == "/api/sessions":
                self._send_json({
                    "current_session_id": state.current_session["id"],
                    "sessions": state.sessions.list_sessions(),
                })
                return

            if path == "/api/knowledge":
                qs = urllib.parse.parse_qs(parsed.query)
                engagement_id = (qs.get("engagement_id") or [None])[0]
                if not self._knowledge_access(engagement_id):
                    return
                items = state.clarity.rag.knowledge.list(
                    query=(qs.get("q") or [""])[0], category=(qs.get("category") or [""])[0],
                    status=(qs.get("status") or [""])[0], scope=(qs.get("scope") or [""])[0],
                    engagement_id=engagement_id,
                )
                self._send_json({"records": items})
                return

            if path == "/api/knowledge/versions":
                qs = urllib.parse.parse_qs(parsed.query)
                rid = (qs.get("id") or [""])[0]
                record = state.clarity.rag.knowledge.get(rid)
                if not record:
                    self._send_json({"error": "Knowledge record not found"}, HTTPStatus.NOT_FOUND)
                    return
                if not self._knowledge_access(record.get("engagement_id") if record.get("scope") == "ENGAGEMENT" else None):
                    return
                self._send_json({"versions": state.clarity.rag.knowledge.versions(rid)})
                return

            if path.startswith("/api/knowledge/"):
                rid = path.rsplit("/", 1)[-1]
                record = state.clarity.rag.knowledge.get(rid)
                if record and not self._knowledge_access(record.get("engagement_id") if record.get("scope") == "ENGAGEMENT" else None):
                    return
                self._send_json({"record": record} if record else {"error": "Knowledge record not found"},
                                HTTPStatus.OK if record else HTTPStatus.NOT_FOUND)
                return

            if path == "/api/session":
                qs = urllib.parse.parse_qs(parsed.query)
                sid = (qs.get("id") or [state.current_session["id"]])[0]
                loaded = state.sessions.load_session(sid)
                if not loaded:
                    self._send_json({"error": "Session not found"}, HTTPStatus.NOT_FOUND)
                    return
                with state.lock:
                    state.current_session = loaded
                    state.agent.messages = list(loaded.get("llm_messages") or [{"role": "system", "content": AUDIT_SYSTEM_PROMPT}])
                self._send_json(loaded)
                return

            self._send_json({"error": f"Not found: {path}"}, HTTPStatus.NOT_FOUND)

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            self._body_cache = None
            if self._from_another_page() or self._read_body() is None:
                return
            try:
                body = self._read_json()
            except Exception:
                body = {}
            if parsed.path.startswith("/api/") and self._platform("PATCH", parsed, body):
                return
            if self._assistant_sessions_route("PATCH", parsed, body):
                return
            if parsed.path.startswith("/api/") and not self._authorize_local_fallback(parsed.path):
                return
            self._send_json({"error": f"Not found: {parsed.path}"}, HTTPStatus.NOT_FOUND)

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            self._body_cache = None
            if self._from_another_page() or self._read_body() is None:
                return
            if parsed.path.startswith("/api/") and self._platform("DELETE", parsed, None):
                return
            if self._assistant_sessions_route("DELETE", parsed):
                return
            if parsed.path.startswith("/api/") and not self._authorize_local_fallback(parsed.path):
                return
            self._send_json({"error": f"Not found: {parsed.path}"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            path = parsed.path
            self._body_cache = None
            if self._from_another_page() or self._read_body() is None:
                return

            if path.startswith("/api/"):
                try:
                    payload = self._read_json()
                except Exception:
                    payload = {}
                if self._platform("POST", parsed, payload):
                    return
                if not self._authorize_local_fallback(path):
                    return

            stopped = re.fullmatch(r"/api/engagements/([\w-]+)/assistant/stop", path)
            if stopped:
                user = state.platform.current_user(self.headers) if state.platform else None
                service = getattr(state, "engagement_assistant", None)
                if not user or not service:
                    self._send_json({"error": "Sign in to use the engagement assistant."}, HTTPStatus.UNAUTHORIZED)
                    return
                try:
                    count = service.stop_turns(user["id"], stopped.group(1), self._read_json().get("session_id"))
                    self._send_json({"ok": True, "stopped": count})
                except ScopedAssistantError as exc:
                    self._send_json({"error": exc.message}, exc.status)
                return

            scoped_turn = re.fullmatch(r"/api/engagements/([\w-]+)/assistant/turn", path)
            if scoped_turn:
                platform = state.platform
                service = getattr(state, "engagement_assistant", None)
                if not platform:
                    self._send_json({"error": "Platform authentication is unavailable."}, HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                user = platform.current_user(self.headers)
                if not user:
                    self._send_json({"error": "Sign in to use the engagement assistant."}, HTTPStatus.UNAUTHORIZED)
                    return
                if user.get("role") not in {"ADMIN", "AUDITOR"}:
                    self._send_json({"error": "The engagement assistant is available to the audit team only."}, HTTPStatus.FORBIDDEN)
                    return
                if not service:
                    self._send_json({"error": "Engagement assistant is unavailable."}, HTTPStatus.SERVICE_UNAVAILABLE)
                    return
                body = self._read_json()
                try:
                    prepared = service.prepare_turn(
                        user["id"], scoped_turn.group(1), body.get("prompt"),
                        body.get("evidence_ids", []), body.get("session_id"),
                        body.get("task_mode", "auto"), body.get("preferences"),
                    )
                except ScopedAssistantError as exc:
                    self._send_json({"error": exc.message}, exc.status)
                    return
                except Exception:
                    self._send_json({"error": "The engagement assistant could not prepare this turn."},
                                    HTTPStatus.INTERNAL_SERVER_ERROR)
                    return

                try:
                    self.send_response(HTTPStatus.OK)
                    self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                    self.send_header("Cache-Control", "no-cache, no-store")
                    self.send_header("Connection", "close")
                    self.end_headers()
                except OSError:
                    prepared.close()
                    return
                ev_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()
                terminal_sent = False

                def emit_scoped(event_name: str, data: dict[str, Any]) -> None:
                    nonlocal terminal_sent
                    if event_name in {"final", "error"}:
                        if terminal_sent:
                            return
                        terminal_sent = True
                    ev_queue.put((event_name, data))

                def scoped_worker() -> None:
                    try:
                        service.run_turn(prepared, str(body.get("prompt") or ""), emit_scoped)
                    except Exception:
                        emit_scoped("error", {"code": "assistant_execution_failed", "retryable": False,
                                              "message": "The assistant could not complete this turn.",
                                              "schema_version": assistant_events.SCHEMA_VERSION,
                                              "turn_id": "server", "seq": 0,
                                              "session_id": prepared.session_id})
                    finally:
                        try:
                            prepared.close()
                        finally:
                            ev_queue.put(None)

                try:
                    threading.Thread(target=scoped_worker, daemon=True).start()
                except Exception:
                    prepared.close()
                    chunk = ("event: error\ndata: " + json.dumps({"message": "The assistant worker could not start."}) + "\n\n").encode("utf-8")
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        pass
                    return
                while True:
                    event = ev_queue.get()
                    if event is None:
                        break
                    event_name, data = event
                    chunk = f"event: {event_name}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except OSError:
                        break
                return

            if path == "/api/reset" or path == "/api/sessions/new":
                with state.lock:
                    state.agent.reset()
                    state.current_session = state.sessions.create_session()
                self._send_json({"ok": True, "session": state.current_session})
                return

            if path == "/api/knowledge":
                body = self._read_json()
                scope = str(body.get("scope", "GENERAL")).upper()
                engagement_id = body.get("engagement_id") if scope == "ENGAGEMENT" else None
                if not self._knowledge_access(engagement_id):
                    return
                try:
                    record = state.clarity.rag.knowledge.create(
                        title=str(body.get("title", "")), content=str(body.get("content", "")),
                        category=str(body.get("category", "general")), status="PENDING", scope=scope,
                        engagement_id=engagement_id, provenance=body.get("provenance") or {}, created_by=self._signed_in(),
                    )
                    AuditTrailLogger(state.output_dir / "audit_trail.jsonl").log(
                        "knowledge_created", {"record_id": record["id"], "status": record["status"],
                                              "scope": record["scope"], "duplicate_of": record["duplicate_of"], "by": record["created_by"]})
                    self._send_json({"ok": True, "record": record}, HTTPStatus.CREATED)
                except (ValueError, TypeError) as exc:
                    self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path.startswith("/api/knowledge/"):
                rid = path.rsplit("/", 1)[-1]
                store = state.clarity.rag.knowledge
                current = store.get(rid)
                if not current:
                    self._send_json({"error": "Knowledge record not found"}, HTTPStatus.NOT_FOUND)
                    return
                if not self._knowledge_access(current.get("engagement_id") if current.get("scope") == "ENGAGEMENT" else None):
                    return
                body = self._read_json()
                by = self._signed_in()
                if body.get("action") == "approve" and by and by in (current["created_by"], current["edited_by"]):
                    self._send_json({"error": "You wrote this note, so somebody else of the audit team has to approve it."}, HTTPStatus.FORBIDDEN)
                    return
                try:
                    if body.get("action") == "delete":
                        ok = store.delete(rid)
                        self._send_json({"ok": ok}, HTTPStatus.OK if ok else HTTPStatus.NOT_FOUND)
                        return
                    changes = body.get("changes") if isinstance(body.get("changes"), dict) else body
                    changes = {k:v for k,v in changes.items() if k != "action"}
                    if body.get("action") in {"approve", "reject", "deprecate"}:
                        changes = {"status": {"approve":"APPROVED", "reject":"REJECTED", "deprecate":"DEPRECATED"}[body["action"]]}
                    elif "status" in changes:
                        self._send_json({"error": "Use an explicit approve, reject or deprecate action to change knowledge status."}, HTTPStatus.BAD_REQUEST)
                        return
                    record = store.update(rid, changes, str(body.get("change_note", body.get("action", "updated"))), by=by)
                    if not record:
                        self._send_json({"error":"Knowledge record not found"}, HTTPStatus.NOT_FOUND)
                    else:
                        AuditTrailLogger(state.output_dir / "audit_trail.jsonl").log(
                            "knowledge_updated", {"record_id": rid, "status": record["status"], "version": record["version"], "by": by})
                        self._send_json({"ok":True, "record":record})
                except (ValueError, TypeError) as exc:
                    self._send_json({"error":str(exc)}, HTTPStatus.BAD_REQUEST)
                return

            if path == "/api/sessions/delete":
                body = self._read_json()
                sid = str(body.get("id", ""))
                ok = state.sessions.delete_session(sid)
                if ok and state.current_session["id"] == sid:
                    with state.lock:
                        rem = state.sessions.list_sessions()
                        state.current_session = (
                            state.sessions.load_session(rem[0]["id"]) if rem else None
                        ) or state.sessions.create_session()
                        state.agent.messages = list(
                            state.current_session.get("llm_messages") or [{"role": "system", "content": AUDIT_SYSTEM_PROMPT}]
                        )
                self._send_json({"ok": ok})
                return

            if path == "/api/workspace":
                body = self._read_json()
                new_dir = Path(str(body.get("directory", ""))).expanduser().resolve()
                if not any(new_dir == root or root in new_dir.parents for root in state.workspace_roots):
                    self._send_json({"error": "This folder is not one the server may use. Allowed: " + ", ".join(map(str, state.workspace_roots))
                                     + ". To allow another, start the server with GENESIS_WORKSPACE_ROOTS set to it."}, HTTPStatus.FORBIDDEN)
                    return
                if not new_dir.exists() or not new_dir.is_dir():
                    self._send_json({"error": f"Directory not found: {new_dir}"}, HTTPStatus.BAD_REQUEST)
                    return
                state.workspace_dir = new_dir
                state.agent.registry.workspace_dir = new_dir
                self._send_json({"ok": True, "workspace": str(state.workspace_dir)})
                return

            if path == "/api/evidence/delete":
                body = self._read_json()
                rel_path = str(body.get("relative_path", "")).strip()
                if not rel_path or rel_path.startswith("/") or ".." in Path(rel_path).parts:
                    self._send_json({"error": "Invalid file path"}, HTTPStatus.BAD_REQUEST)
                    return
                target = (state.workspace_dir / rel_path).resolve()
                if state.workspace_dir not in target.parents or not target.exists() or not target.is_file():
                    self._send_json({"error": "File not found in workspace"}, HTTPStatus.NOT_FOUND)
                    return
                target.unlink()
                AuditTrailLogger(state.output_dir / "audit_trail.jsonl").log(
                    "file_deleted", {"relative_path": rel_path, "path": str(target)}
                )
                self._send_json({"ok": True, "deleted": rel_path})
                return

            if path == "/api/upload":
                body = self._read_json()
                filename = Path(str(body.get("filename", ""))).name
                content_b64 = str(body.get("content_base64", ""))
                if not filename or not content_b64:
                    self._send_json({"error": "filename and content_base64 are required"}, HTTPStatus.BAD_REQUEST)
                    return
                raw_bytes = base64.b64decode(content_b64)
                dest = state.workspace_dir / filename
                dest.write_bytes(raw_bytes)
                AuditTrailLogger(state.output_dir / "audit_trail.jsonl").log(
                    "file_uploaded", {"filename": filename, "size_bytes": len(raw_bytes), "dest": str(dest)}
                )
                self._send_json({"ok": True, "filename": filename, "path": str(dest), "size_bytes": len(raw_bytes)})
                return

            if path == "/api/auto-audit":
                res = run_automated_audit(str(state.workspace_dir), output_dir=str(state.output_dir))
                self._send_json(res)
                return

            if path == "/api/chat":
                body = self._read_json()
                prompt = str(body.get("prompt", "")).strip()
                attached_files = [str(f) for f in (body.get("attached_files") or [])]
                engagement_id = str(body.get("engagement_id") or "").strip() or None
                if not prompt:
                    self._send_json({"error": "Empty prompt"}, HTTPStatus.BAD_REQUEST)
                    return
                platform_user = None
                if engagement_id:
                    platform = state.platform
                    user = platform.current_user(self.headers) if platform else None
                    if not platform or not user:
                        self._send_json({"error": "Sign in to use engagement evidence with the assistant."}, HTTPStatus.UNAUTHORIZED)
                        return
                    if user.get("role") != "ADMIN":
                        self._send_json({"error": "The legacy assistant is restricted to administrators."}, HTTPStatus.FORBIDDEN)
                        return
                    engagement = platform.db.get_engagement(engagement_id)
                    if not engagement or not platform.auth.can_access_engagement(user, engagement_id):
                        self._send_json({"error": "You do not have access to this engagement."}, HTTPStatus.FORBIDDEN)
                        return
                    platform_user = user

                    # Validate all scoped context before committing the SSE
                    # response or launching the background worker.
                    live_user = platform.db.get_user_by_id(str(user.get("id") or ""))
                    if (not live_user or not live_user.get("is_active")
                            or live_user.get("role") != "ADMIN"
                            or not platform.auth.can_access_engagement(live_user, engagement_id)):
                        self._send_json({"error": "You do not have valid access to this engagement."}, HTTPStatus.FORBIDDEN)
                        return
                    platform_user = live_user

                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "close")
                self.end_headers()

                ev_queue: queue.Queue[tuple[str, dict[str, Any]] | None] = queue.Queue()

                def emit(event_name: str, data: dict[str, Any]) -> None:
                    ev_queue.put((event_name, data))

                def worker() -> None:
                    try:
                        _stream_agent_turn(state, prompt, attached_files, emit, engagement_id=engagement_id,
                                            platform_user=platform_user)
                    finally:
                        ev_queue.put(None)

                threading.Thread(target=worker, daemon=True).start()

                while True:
                    item = ev_queue.get()
                    if item is None:
                        break
                    ev_name, data = item
                    chunk = f"event: {ev_name}\ndata: {json.dumps(data, default=str)}\n\n".encode("utf-8")
                    try:
                        self.wfile.write(chunk)
                        self.wfile.flush()
                    except BrokenPipeError:
                        break
                return

            self._send_json({"error": f"Not found: {path}"}, HTTPStatus.NOT_FOUND)

    return AuditWebHandler


def serve_web(
    host: str = "127.0.0.1",
    port: int = 8787,
    model: str | None = None,
    base_url: str | None = None,
    workspace_dir: str = "./sample_audit_data",
    output_dir: str = "./audit_output",
) -> None:
    """Start the local AuditAgent web server."""
    state = WebAppState(model=model, base_url=base_url, workspace_dir=workspace_dir, output_dir=output_dir)
    server = ThreadingHTTPServer((host, port), make_handler(state))
    print(f"AuditAgent Web UI running at http://{host}:{port}")
    print(f"Model: {state.model} | Workspace: {state.workspace_dir}")
    if getattr(state, "platform", None) is not None:
        print("Platform API enabled. Seeded sign-in addresses:")
        for row in state.platform.db.list_users():
            print(f"  {row['role']:<8} {row['email']}")
        print("  (initial passwords are set at seed time; change them in Administration)")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down AuditAgent Web UI.")
        server.server_close()
