# GenesisAI — Frontend / Backend API Contract

The web UI lives entirely in `audit_agent/web/static/index.html` (single file; the
server only serves that one asset, so no build step and no extra static route is
required). The previous chat-only interface is kept at `index.legacy.html` for
reference — it is not served.

This document lists **every endpoint the UI calls**. The UI never invents data: a
route that returns `404` produces an explicit "backend endpoint not available"
state on screen instead of a placeholder figure.

---

## 1. Capability detection and the two run modes

On boot the UI issues `GET /api/auth/me`.

| Response | Mode | Behaviour |
|---|---|---|
| `404` | **local** | No sign-in. The operator is treated as an auditor. Only the routes in §2 are called — the UI does **not** issue requests to unimplemented platform routes at all. Client portal and administration screens explain that role separation is inactive. |
| `401` | **platform** | The login screen is shown. |
| `200 {user}` | **platform** | The full three-role product is enabled. |

> **Fixed.** `AuditWebHandler` used `protocol_version = "HTTP/1.1"` (keep-alive)
> but replied `404` to an unknown `POST` **without reading the request body**, so
> the unread body was parsed as the next request on the same connection
> (observed: `req1 404`, `req2 501`). `do_POST` now reads the body once before
> dispatch. Covered by `TestKeepAliveRegression`.

---

## 2. Routes this server already implements (used as-is)

`GET /api/health` · `GET /api/evidence` · `GET /api/trail` · `GET /api/reports` ·
`GET /api/report?name=` · `GET /api/download?name=` · `GET /api/dataset?name=` ·
`GET /api/sessions` · `GET /api/session?id=` · `POST /api/sessions/new` ·
`POST /api/sessions/delete` · `POST /api/chat` (SSE) · `POST /api/upload` ·
`POST /api/workspace` · `POST /api/evidence/delete` · `POST /api/auto-audit` ·
`GET|POST /api/knowledge` · `GET /api/knowledge/versions?id=` · `POST /api/knowledge/{id}`

Health keys consumed: `running`, `configured_model`, `model_available`, `models`,
`workspace`, `output_dir`, `datasets`.
Trail keys consumed: `timestamp_utc`, `event_type`, plus any other fields (rendered
as detail).

---

## 3. Authentication

| Method | Path | Request | Response |
|---|---|---|---|
| POST | `/api/auth/login` | `{email, password}` | `{token, expires_at, user}` · `401` on bad credentials |
| POST | `/api/auth/logout` | — | `{ok:true}` |
| GET | `/api/auth/me` | — | `{user}` · `401` when the token is absent or expired |

The token is sent on every request as both `Authorization: Bearer <token>` and
`X-Genesis-Token`. `user` = `{id, full_name, email, role, org_id, org_name?}`
with `role ∈ {ADMIN, AUDITOR, CLIENT}`.

Login also sets `genesis_token` as an `HttpOnly; SameSite=Strict` cookie, and the
server accepts it as a fallback. This exists for file downloads: an
`<a download>` link cannot carry an `Authorization` header, and putting a token
in the URL would leak it into history and logs.

**Seeded accounts** (created on first start, change them in Administration):
`admin@genesisai.local` / `Admin@1234`, `auditor@genesisai.local` / `Auditor@1234`,
`client.acme@acme.local` and `client.globex@globex.local` / `Client@1234`.

---

## 4. Dashboard

`GET /api/dashboard` →

```jsonc
{ "metrics": { "active_engagements": 0, "open_tasks": 0, "documents_for_review": 0,
               "processing_failures": 0, "open_exceptions": 0, "workpapers_in_review": 0,
               "overdue_requests": 0, "reconciliation_runs": 0,
               "unread_messages": 0 },
  "queues":  { "tasks": [...], "exceptions": [...], "workpapers": [...] } }
```

Any key that is omitted renders as `—`; it is never guessed. `metrics` also feeds
the navigation badges.

---

## 5. Engagements, tasks, requests, clarifications

| Method | Path | Notes |
|---|---|---|
| GET | `/api/engagements` | `{engagements:[{id,name,org_id,org_name,reporting_period,status,audit_areas[],deadline,open_exceptions?,created_at,created_by_name?}]}` — must already be filtered by role |
| POST | `/api/engagements` | `{name,org_id,reporting_period,deadline,status,audit_areas[]}` |
| GET | `/api/engagements/{id}` | `{engagement, members[], tasks[], document_requests[], reconciliation_runs[], metrics:{evidence_count,open_exceptions,workpapers,completion_pct}}` |
| POST | `/api/engagements/{id}` | partial update |
| GET/POST | `/api/tasks`, `/api/tasks/{id}` | `{engagement_id,title,audit_area,assigned_to,due_date,status}` with `status ∈ {NOT_STARTED,IN_PROGRESS,DONE}` |
| GET/POST | `/api/document-requests`, `/api/document-requests/{id}` | `status ∈ {REQUESTED,SUBMITTED,ACCEPTED}` |
| GET/POST | `/api/clarifications` | `{engagement_id,message,is_internal}`; `is_internal` items must never reach a client |

---

## 6. Evidence

| Method | Path | Notes |
|---|---|---|
| GET | `/api/evidence?engagement_id=` | `{evidence:[evidence_item]}` |
| POST | `/api/evidence/upload` | `{engagement_id, filename, content_base64, category}` |
| GET | `/api/evidence/{id}/preview?sheet=` | `{sheets:[names], columns:[names], sample_rows:[{}], row_count}` |
| POST | `/api/evidence/{id}` | `{action:"delete"}` — retires the register entry; the stored original is never unlinked, so the hash and chain of custody survive |

`evidence_item` = `{id, engagement_id, original_filename, extension, category,
size_bytes, sha256, version, duplicate_of, processing_status, validation_error,
uploaded_at, uploaded_by_name}` with
`processing_status ∈ {QUEUED,PROCESSING,PARSED,FAILED,RETIRED}`.
The UI accepts `extension` with or without a leading dot.

Client-side validation already applied before upload: extension in
`xlsx,xls,csv,pdf,docx,json,jsonl,tsv,txt`, size ≤ 40 MB, non-empty. **Validate
again server-side** — the UI check is a convenience, not a control.

---

## 7. Reconciliation

| Method | Path | Notes |
|---|---|---|
| POST | `/api/reconciliation/suggest-mapping` | `{mapping:{left_ref,left_date,…}}` from header-name heuristics — presented as a suggestion requiring confirmation |
| POST | `/api/reconciliation/run` | see below |
| GET | `/api/reconciliation/runs?engagement_id=` | `{runs:[{id,created_at,status,summary}]}` |
| GET | `/api/reconciliation/runs/{id}` | `{run:{id,created_at,status,mapping,result,created_by_name}}` |
| POST | `/api/reconciliation/runs/{id}/match` | `{left_index,right_index,comment}` — comment is mandatory in the UI |

Run request:

```jsonc
{ "engagement_id": "...", "left_evidence_id": "...", "right_evidence_id": "...",
  "mapping": { "left_ref":"", "left_date":"", "left_amount":"", "left_debit":"",
               "left_credit":"", "left_narration":"",
               "right_ref":"", "right_date":"", "right_amount":"", "right_debit":"",
               "right_credit":"", "right_narration":"" },
  "rules":   { "amountTolerance":0.01, "dateWindowDays":3,
               "allowGrouped":true, "caseInsensitiveRef":true } }
```

The response `result` is rendered directly from the existing
`multi_pass_reconcile` output — `columns_used`, `summary`, `pass1_reference_matches`,
`pass2_date_amount_matches`, `pass3_amount_only_matches`, `grouped_matches`,
`amount_mismatches`, `date_mismatches`, `verification_candidates`,
`unmatched_left`, `unmatched_right`. No remapping is needed.

**Column names.** The evidence preview returns the original headers (`Date`,
`Voucher`) but the engine matches against cleaned snake_case records (`date`,
`voucher`). `/api/reconciliation/run` accepts either spelling and resolves it
before calling the engine; a name that matches neither is a **400** naming the
column, and no run is stored.

**Fallback, still in place:** if `/api/reconciliation/run` is unavailable the UI runs
the same deterministic engine through `POST /api/chat` and reads the real
`multi_pass_reconcile` output from the `tool_result` SSE event. Verified working
against the sample data (4,362 book rows vs 4,730 bank rows, 4,340 matched,
variance 0.00). Manual matching stays disabled in that mode, because a reviewer
decision must be persisted — it is never held in the browser.

---

## 8. Exceptions

| Method | Path | Notes |
|---|---|---|
| GET | `/api/exceptions?engagement_id=&status=&severity=` | `{exceptions:[…]}` |
| POST | `/api/exceptions` | create (fields below) |
| POST | `/api/exceptions/{id}` | `{status, auditor_decision, reviewer_comments}` |
| POST | `/api/exceptions/from-run` | `{engagement_id, run_id}` — reports the count; `ReconciliationService` already records exceptions when a run completes, so this never duplicates them |

Fields: `{id, engagement_id, run_id, category, source_ref, source_file, amount,
txn_date, description, severity, suggested_resolution, auditor_decision,
reviewer_comments, status, history[], created_at, updated_at}`.
`status ∈ {OPEN, UNDER_REVIEW, RESOLVED, REJECTED, ESCALATED}`,
`severity ∈ {HIGH, MEDIUM, LOW}`. `history[]` = `{action|status, at, by_name, comment}`.
The UI refuses to close an exception without an `auditor_decision`.

---

## 9. Workpapers

| Method | Path | Notes |
|---|---|---|
| GET | `/api/workpapers?engagement_id=` | list |
| GET | `/api/workpapers/{id}` | `{workpaper:{…, results, evidence[], history[]}}` |
| POST | `/api/workpapers` | create from a run: `{engagement_id, wp_ref, audit_area, objective, procedure_performed, conclusion, run_id, reporting_period}` |
| POST | `/api/workpapers/{id}` | `{action:"submit"\|"approve"\|"reject", conclusion?}` or a field update |
| GET | `/api/workpapers/{id}/export?fmt=xlsx\|pdf` | binary download |

`approval_status ∈ {DRAFT, PENDING_REVIEW, APPROVED, REJECTED}` — the service
names the review state `PENDING_REVIEW`; the UI also accepts `IN_REVIEW`.
Exports are built from the stored validated results, not from generated prose.

Approval is refused with **409** while any exception on the engagement is `OPEN`,
`UNDER_REVIEW` or `ESCALATED`, and with **400** when there is no conclusion.

---

## 10. Client portal (all client-safe)

| Method | Path | Returns |
|---|---|---|
| GET | `/api/portal/overview` | `{organisation_name, engagements[], outstanding_requests, documents_submitted, deliverables_available}` |
| GET | `/api/portal/requests` | `{requests:[{id,engagement_id,engagement_name,title,description,audit_area,due_date,status,submitted_files[]}]}` |
| GET | `/api/portal/documents` | `{documents:[{id,filename,size_bytes,engagement_name,request_title,status,validation_error,uploaded_at}]}` |
| GET | `/api/portal/messages` | `{messages:[{author_name,author_role,message,created_at,engagement_id,request_title}]}` — internal notes excluded |
| POST | `/api/portal/messages` | `{message, engagement_id}` |
| GET | `/api/portal/deliverables` | `{deliverables:[{id,title,filename,engagement_name,reporting_period,approved_at,download_url}]}` — approved only |
| GET | `/api/portal/activity` | `{activity:[{title,action,detail,created_at,engagement_name}]}` — client-visible log entries only |
| POST | `/api/portal/upload` | `{request_id, engagement_id, filename, content_base64}` |

These routes must enforce the organisation boundary themselves. The UI never
requests internal notes, model configuration, unapproved findings or technical
logs from a client session, but that is a product decision, not a control.

---

## 11. Administration

| Method | Path | Notes |
|---|---|---|
| GET/POST | `/api/admin/users`, `/api/admin/users/{id}` | `{users:[{id,full_name,email,role,org_id,org_name,is_active,last_login}]}`; updates send `{is_active}` or `{role}` |
| GET/POST | `/api/admin/organisations` | `{organisations:[{id,name,industry,engagement_count,user_count,created_at}]}` |
| GET | `/api/admin/logs?engagement_id=&limit=` | `{logs:[{id,created_at,actor_name,actor_role,action,target_type,target_id,engagement_id,is_client_visible}]}` |
| GET | `/api/admin/health` | `{queued_files,failed_files,runs_24h,failures:[{created_at,filename,engagement_name,error}]}` |
| GET/POST | `/api/admin/model` | `{model,base_url,num_ctx,timeout,keep_alive,max_steps}` |
| GET | `/api/admin/templates` | `{templates:[{id,template_id,name,audit_area,format,version,engine,status,description}]}` — built-in templates backed by the Excel and PDF workpaper generators |
| GET | `/api/admin/methodology` | `{procedures:[{id,name,audit_area,engine,status,deterministic}]}` — procedures exposed by the built-in deterministic tool registry |

---

## 12. Assistant

`POST /api/chat` is used unchanged (SSE events `clarity`, `status`, `tool_start`,
`tool_result`, `final`, `error`). The UI additionally sends `engagement_id` when an
engagement is selected; ignoring it is safe.

The chat workspace appends the user's response preferences to the prompt as a
visible `[Response preferences: …]` suffix, so the conversation title derived from
`prompt[:48]` stays clean and the user can see exactly what the model was told.

A client-safe assistant endpoint is **not** yet called. If one is added, it must
not return tool traces, internal notes or other organisations' data.

---

## 12a. Metrics deliberately omitted

`/api/dashboard` returns no `unread_messages` key: nothing records a read state,
so the figure cannot be produced honestly. The UI renders a missing metric as an
em dash rather than a zero.

## 13. UI conventions worth preserving

- **Status vocabularies** are the ones listed above; the UI colours chips from them.
- **Monetary values** are rendered with negatives in parentheses and tabular figures.
- **Every destructive or irreversible action** goes through a confirmation dialog
  that states what happens and whether it can be undone.
- **AI output is never presented as a conclusion.** Suggested mappings, candidate
  matches and suggested resolutions are labelled as suggestions and require an
  explicit auditor action to take effect.
- **No fabricated figures.** If a value is missing it renders as `—`; if a route is
  missing the screen says so and names the route.
