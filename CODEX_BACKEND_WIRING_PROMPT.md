# Prompt for Codex — expose the platform services over HTTP

> **STATUS: IMPLEMENTED.** The wiring described below was carried out in
> `audit_agent/web/platform_api.py` (new), with a small hook and the keep-alive
> fix in `audit_agent/web/server.py`. 43 tests in `tests/test_platform_api.py`
> cover it and pass. This file is kept as the specification that was followed.
>
> **Still open for Codex** (not touched here, because it is matching logic in
> `audit_agent/tools/analyzer.py` that is being actively changed):
> - `tests/test_audit_agent.py::test_multi_signal_reconciliation_queries_are_review_only`
>   expects `unmatched_left == 1`, gets `0`.
> - `tests/test_platform_phase3.py::test_reconciliation_invalid_mapping_hard_stop_and_manual_match`
>   expects `reference_exact_matches == 1`, gets `0`.
>
> Both reproduce without any of the changes made here.

---


Copy everything below the line into Codex.

---

## Task

In `/Users/apple/Documents/audit-agent`, wire the existing platform services into
the HTTP layer so the new front end works against real data. This is **backend
only**.

**Do not modify `audit_agent/web/static/index.html` or `index.legacy.html`.** The
front end is finished and is owned by a separate workstream. If you believe the UI
must change, write the reason in a comment in your summary instead of editing it.

### Read first
- `FRONTEND_API_CONTRACT.md` — the authoritative list of every endpoint the UI
  calls, with exact request and response shapes. Match it exactly, including key
  names and enum values.
- `GENESISAI_DOCUMENTATION.md` — product reference.

### What already exists — reuse it, do not rebuild
- `audit_agent/platform/db.py` — `PlatformDB` with the full schema
  (organisations, users, auth_sessions, engagements, engagement_members,
  audit_tasks, document_requests, clarifications, evidence_items,
  reconciliation_runs, exceptions, workpapers, system_audit_logs).
- `audit_agent/platform/auth.py` — `AuthService` with
  `seed_default_users_and_orgs`, `create_user`, `login`, `authenticate`,
  `logout`, `can_access_engagement`.
- `audit_agent/platform/services.py` — `EvidenceService`,
  `ReconciliationService`, `ExceptionService`, `WorkpaperService`.
- `audit_agent/web/server.py` — the HTTP handler. It currently exposes only the
  chat, workspace, evidence-folder, reports, dataset, session and knowledge
  routes. It imports nothing from `audit_agent.platform`.

Everything below is the missing HTTP layer.

---

## 1. Fix this bug first

`AuditWebHandler` sets `protocol_version = "HTTP/1.1"`, so connections are
keep-alive, but the not-found branch of `do_POST` replies **without reading the
request body**. The unread body is then parsed as the start of the next request on
the same connection and fails with `400 Bad request syntax`. Reproduce:

```bash
curl -s -o /dev/null -w 'req1: %{http_code}\n' -X POST http://127.0.0.1:8787/api/does-not-exist \
  -H 'Content-Type: application/json' --data-binary '{"a":1}' \
  --next -s -o /dev/null -w 'req2: %{http_code}\n' http://127.0.0.1:8787/api/health
```

Observed on the running server: `req1: 404`, then `req2: 501` — the health check
on the reused connection fails because the server is still parsing the previous
body. Depending on the leftover bytes this surfaces as 400 or 501. After the fix
it must read `req1: 404`, `req2: 200`.

Fix: drain `Content-Length` bytes on **every** POST path, including 404, 400, 401
and 403 replies. The simplest correct shape is to read the body once at the top of
`do_POST` before any dispatch.

---

## 2. Application state

Extend `WebAppState` with:

```python
self.db = PlatformDB(self.output_dir / "platform.sqlite3")
self.auth = AuthService(self.db)
self.auth.seed_default_users_and_orgs()
self.evidence_svc = EvidenceService(self.db, self.output_dir / "evidence")
self.recon_svc = ReconciliationService(self.db, self.evidence_svc)
self.exception_svc = ExceptionService(self.db)
self.workpaper_svc = WorkpaperService(self.db, self.output_dir)
```

Print the seeded sign-in addresses once at start-up so the operator can log in.

## 3. Authentication middleware

Read the bearer token from `Authorization: Bearer <token>`, falling back to the
`X-Genesis-Token` header. Resolve it with `AuthService.authenticate`.

- `GET /api/auth/me` returns `{"user": …}` when valid, **401** otherwise. It must
  never 404 once this work lands — the UI uses a 404 on this route as the signal
  that the platform is absent and silently drops into local mode.
- Every platform route returns **401** when the token is missing or expired and
  **403** when the role or engagement check fails. Never 200 with an empty list in
  place of a refusal.
- Password hashes must never appear in any response.
- Keep the existing non-platform routes working unauthenticated so the local
  workspace mode still functions if the operator has no account.

## 4. Routes to add

Implement exactly the paths and payloads in `FRONTEND_API_CONTRACT.md` §3–§11.
Mapping to the services:

| Route | Implementation |
|---|---|
| `POST /api/auth/login` | `auth.login(email, password)` → `{token, expires_at, user}`; 401 on `None` |
| `POST /api/auth/logout` | `auth.logout(token)` |
| `GET /api/auth/me` | `auth.authenticate(token)` |
| `GET /api/engagements` | `db.list_engagements_for_user(user)`; add `org_name` and `open_exceptions` per row |
| `POST /api/engagements` | `db.create_engagement(...)`; ADMIN and AUDITOR only |
| `GET /api/engagements/{id}` | gate on `auth.can_access_engagement`; return `engagement`, `members`, `tasks`, `document_requests`, `reconciliation_runs`, and the `metrics` block the contract lists |
| `POST /api/engagements/{id}` | partial update |
| `GET/POST /api/tasks`, `POST /api/tasks/{id}` | `db.create_task`, `db.list_tasks`, plus a status update |
| `GET/POST /api/document-requests`, `POST /api/document-requests/{id}` | `db.create_document_request`, `db.list_document_requests`, `db.update_document_request_status` |
| `GET/POST /api/clarifications` | `db.add_clarification`, `db.list_clarifications`; `include_internal` is **true only for ADMIN and AUDITOR** |
| `GET /api/evidence?engagement_id=` | `evidence_svc.list_evidence` — keep the existing no-argument behaviour (workspace folder listing) unchanged when `engagement_id` is absent |
| `POST /api/evidence/upload` | `evidence_svc.ingest_file(user=…, engagement_id=…, filename=…, raw_bytes=base64.b64decode(...), category=…, request_id=…)` |
| `GET /api/evidence/{id}/preview` | `evidence_svc.preview_evidence`; return `sheets`, `columns`, `sample_rows`, `row_count` |
| `POST /api/evidence/{id}` with `{"action":"delete"}` | soft delete; never unlink the stored original |
| `POST /api/reconciliation/suggest-mapping` | optional; header-name heuristics or the local model. If you skip it, return 404 — the UI falls back to its own suggestions |
| `POST /api/reconciliation/run` | `recon_svc.run_reconciliation(...)`; return the whole `get_run` record. Re-raise mapping validation errors as **400** with the message intact — the UI shows it verbatim |
| `GET /api/reconciliation/runs`, `GET /api/reconciliation/runs/{id}` | list and `recon_svc.get_run` |
| `POST /api/reconciliation/runs/{id}/match` | `recon_svc.manual_match`; reject an empty `comment` with 400 |
| `GET /api/exceptions` | `exception_svc.list_exceptions(engagement_id, status, severity)` |
| `POST /api/exceptions` | manual creation with the contract's fields |
| `POST /api/exceptions/{id}` | `exception_svc.update_exception`; 400 when `RESOLVED` or `REJECTED` arrives with an empty `auditor_decision` |
| `POST /api/exceptions/from-run` | bulk-create from a stored run |
| `GET/POST /api/workpapers`, `GET/POST /api/workpapers/{id}` | `workpaper_svc.*`; `POST {action}` routes to `transition` |
| `GET /api/workpapers/{id}/export?fmt=` | `workpaper_svc.export_workpaper`; stream the file with `Content-Disposition: attachment` |
| `GET/POST /api/admin/users`, `/api/admin/organisations`, `GET /api/admin/logs` | ADMIN only; `db.list_users`, `auth.create_user`, `db.update_user_status`, `db.list_organisations`, `db.create_organisation`, `db.list_audit_logs` |
| `GET /api/admin/health` | counts of queued and failed `evidence_items`, runs in the last 24 hours, and the failure rows |
| `GET/POST /api/admin/model` | persist `{model, base_url, num_ctx, timeout, keep_alive, max_steps}` as JSON in `output_dir` and apply it to the live `OllamaClient` |
| `GET /api/admin/templates`, `GET /api/admin/methodology` | may stay 404 for now; the UI shows the built-in procedure library instead |

### Helpers that do not exist yet — add them to `PlatformDB`

`db.py` currently has no `update_engagement`, no `update_task`, no
`create_exception`, no "list reconciliation runs for an engagement" and no
dashboard aggregates. Add them there rather than writing SQL inside the request
handler, and keep the handler thin.

Confirmed existing helpers you should call rather than duplicate:
`create_organisation`, `list_organisations`, `create_user`, `get_user_by_email`,
`get_user_by_id`, `list_users`, `update_user_status`, `create_auth_session`,
`get_auth_session`, `delete_auth_session`, `create_engagement`, `get_engagement`,
`list_engagements_for_user`, `assign_engagement_member`, `is_engagement_member`,
`create_task`, `list_tasks`, `create_document_request`,
`list_document_requests`, `update_document_request_status`, `add_clarification`,
`list_clarifications`, `log_event`, `list_audit_logs`.

### Two aggregates that need new queries

**`GET /api/dashboard`** — return `metrics` with exactly these keys, each a real
count scoped to the caller: `active_engagements`, `open_tasks`,
`documents_for_review`, `processing_failures`, `open_exceptions`,
`workpapers_in_review`, `overdue_requests`, `reconciliation_runs`,
`unread_messages`. Also return `queues` with `tasks`, `exceptions` and
`workpapers` assigned to the caller. Omit a key you cannot compute honestly —
the UI renders a missing key as `—` and will not invent a number.

**`/api/portal/*`** (§10 of the contract) — `overview`, `requests`, `documents`,
`messages` (POST too), `deliverables`, `activity`, `upload`. Every one is
CLIENT-scoped:
- filter by `user["org_id"]` in SQL, not in Python after the fact;
- `deliverables` returns only workpapers with `approval_status = 'APPROVED'`;
- `messages` excludes `is_internal = 1`;
- `activity` returns only `system_audit_logs` rows with `is_client_visible = 1`;
- `upload` reuses `evidence_svc.ingest_file` and sets the document request to
  `SUBMITTED`.

## 5. Rules that must hold

- Clients can never reach exception decisions, workpaper approval, procedure
  execution, model configuration, internal clarifications or another
  organisation's rows — enforce this in the handler, not only in the UI.
- Validate every upload server-side: extension in
  `xlsx, xls, csv, pdf, docx, json, jsonl, tsv, txt`, size ≤ 40 MB, non-empty,
  filename sanitised, path confined to the storage root.
- Write a `system_audit_logs` row for every state change: login, upload,
  reconciliation run, manual match, exception decision, workpaper transition,
  knowledge approval, user and role change.
- Return errors as `{"error": "<message a user can act on>"}` with the right
  status code. The UI displays the message verbatim.

## 6. Tests

Extend the `tests/` suite (synthetic data, known expected answers):

1. Login succeeds, a wrong password returns 401, an expired token returns 401.
2. A client of org A receives 403 on an engagement of org B, on every route.
3. A client cannot approve a workpaper, decide an exception or run a procedure.
4. Internal clarifications never appear in a client response.
5. Upload accepts a valid XLSX and rejects a wrong extension, an oversized file
   and an empty file.
6. A reconciliation with an invalid column mapping returns 400 and stores no run.
7. A valid reconciliation stores the run, creates exceptions and matches the
   deterministic engine's figures.
8. A manual match without a comment is rejected; with one it is recorded in the
   history.
9. A workpaper cannot be approved while its exceptions are open; approval is
   recorded with the approver and a new version.
10. Knowledge created through the API starts as `PENDING`.
11. A POST to an unknown path does not corrupt the next request on the same
    connection.
12. The system behaves correctly with Ollama unavailable: deterministic routes
    still return 200.

## 7. Acceptance check

With the server running on `http://127.0.0.1:8787`:

```bash
curl -s -X POST http://127.0.0.1:8787/api/auth/login -H 'Content-Type: application/json' -d '{"email":"auditor@genesisai.local","password":"Auditor@1234"}'
```

Then open the UI in a browser and confirm: the login screen appears instead of the
local-mode banner; the dashboard shows real counts; the engagement switcher lists
seeded engagements; evidence upload, a reconciliation run, an exception decision
and a workpaper export all work; and signing in as
`client.acme@acme.local` / `Client@1234` shows only the client portal, with no
Acme data visible to the Globex client account.

Report changed files, tests passed and failed, and anything left undone. Do not
skip a failing test silently.
