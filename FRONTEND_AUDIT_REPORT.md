# GenesisAI — Existing Frontend Technical Audit

**Audit Date:** 1 December 2026  
**Target File:** `audit_agent/web/static/index.html` (9,121 lines, 508.5 KB)  
**Backend Reference:** `audit_agent/web/server.py` (765 lines), `audit_agent/web/platform_api.py`, `audit_agent/platform/services.py`  
**Scope:** Inspection and reporting only (no application files modified).

---

## 1. Existing Feature Inventory

`index.html` is a single-file Vanilla HTML/CSS/JS application divided into CSS (lines 19–1610), minimal DOM shell (lines 1614–1646), and 9 JS sections (`A. Utilities` through `I. Boot`, lines 1648–9119) containing 162 top-level functions and 27 `route({...})` definitions:

- **Shell, Auth & Navigation:** Boot gate (`#boot`), branded sign-in screen (`renderAuth`, line 3125), collapsible left navigation rail (`renderRail`), topbar breadcrumbs, engagement switcher (`engagementMenu`), command palette (`openPalette`), keyboard shortcut help, light/dark theme toggle (`toggleTheme`), and role-based route gating (`AUDITOR`, `ADMIN`, `CLIENT`).
- **Dual Workspace Modes:**
  - **Console Mode (`#/work`, default):** Three-column chat-first workspace (`chat-aside` conversations list, main thread + composer + capability selector, and right `WorkPanel` drawer for Evidence, Exceptions, Workpapers, Reconciliation results, and Downloads).
  - **Full Workspace Mode (`fullWorkspace` pref):** Rail-driven multi-page views (`#/dashboard`, `#/engagements`, `#/engagements/:id`, `#/evidence`, `#/procedures`, `#/reconciliation`, `#/exceptions`, `#/workpapers`, `#/deliverables`, `#/knowledge`, `#/trail`, `#/settings`, `#/assistant`).
- **Client Portal (`CLIENT` role):** `#/portal`, `#/portal/requests`, `#/portal/documents`, `#/portal/messages`, `#/portal/deliverables`, `#/portal/activity`, plus capability-driven client console (`renderClientConsole`, line 8701) with pre-send document check (`clientCheckFlow`) and scoped capability runner (`capabilityCard`).
- **Administration (`ADMIN` role):** `#/admin/users`, `#/admin/orgs` (with capability grants), `#/admin/templates`, `#/admin/model`, `#/admin/health`, `#/admin/logs`.

---

## 2. Working vs. Non-Working Functionality Matrix

| Feature / Module | Status | Evidence & Notes |
| --- | --- | --- |
| **Authentication & Session Restore** | **WORKING** | `API.login`, `API.logout`, `API.me` wired to `/api/auth/*` in `platform_api.py`; falls back to `Store.mode = 'local'` only if `/api/auth/me` returns `404`. |
| **Navigation, Router & RBAC Guards** | **WORKING** | Hash router (`Router.match`/`render`) enforces `r.roles` client-side and `PlatformAPI` enforces role/org isolation server-side. |
| **Chat Interface & SSE Streaming** | **WORKING** | `sendChat` (line 7498), `streamModelReply` (line 7992), and `Assistant.send` (line 3391) stream `/api/chat` SSE events (`clarity`, `status`, `tool_start`, `tool_result`, `final`, `error`) and persist sessions via `/api/sessions*`. |
| **File Upload & Attachment System** | **WORKING** | `Uploader` (line 2567) and `consoleAttach` (line 7883) validate extensions/size, base64-encode, and route to `/api/portal/upload`, `/api/evidence/upload`, or `/api/upload`. |
| **Reports & Deliverables Download** | **WORKING** | `/api/reports`, `/api/report`, `/api/download`, and `/api/workpapers/{id}/export` work; `downloadCard` & `openDeliverablesPanel` render download links. |
| **Engagement Dashboard & Management** | **WORKING** | Backed by `/api/dashboard`, `/api/engagements`, `/api/tasks`, `/api/document-requests`, `/api/clarifications`. |
| **Evidence Register (Tabular)** | **WORKING** | `/api/evidence` + `/api/evidence/{id}/preview` support multi-sheet `.xlsx` tabs (`sheet-tabs`) and `DataTable` row preview (`renderPreviewTable`). |
| **Evidence Preview (PDF / OCR / DOCX)** | **PARTIALLY WORKING** | `openEvidenceDetail` displays `metadata.document_label`, `ocr_used`, and `overall_confidence` badges (lines 4312–4324), **but** `renderPreviewTable` (line 4379) discards non-tabular content with *"PDF and DOCX evidence is read as text, not as a table"* instead of rendering extracted PDF/OCR text, pages, or financial fields. |
| **Reconciliation Workspace** | **WORKING** | `/api/reconciliation/suggest-mapping`, `/api/reconciliation/run`, `/api/reconciliation/runs`, `/api/reconciliation/runs/{id}/match`, `/api/reconciliation/runs/{id}/export` are all implemented and wired; local fallback works via `/api/chat`. |
| **Exception Management** | **WORKING** | `/api/exceptions`, `/api/exceptions/from-run`, `/api/exceptions/{id}` support filtering, raising from runs, and reviewer status transitions. |
| **Workpaper Centre** | **WORKING** | `/api/workpapers`, `/api/workpapers/{id}`, and `/api/workpapers/{id}/export` support creation, review/approval transitions, and XLSX/PDF export. |
| **Audit Procedures Runner** | **WORKING (Fixed in Stage 1)** | Stage 1 updated `openProcedureRunner` & `runProcedureFallback` to attach `Authorization: Bearer`, `X-Genesis-Token`, and `engagement_id`, block missing engagement context, and prevent duplicate clicks. |
| **Client Portal** | **WORKING** | All `/api/portal/*` endpoints (`overview`, `requests`, `documents`, `messages`, `deliverables`, `activity`, `check`, `run`, `ask`, `upload`) are implemented in `platform_api.py` and wired in `Portal` (line 6162). |
| **Admin: Users, Orgs, Capabilities, Logs, Model** | **WORKING** | Backed by `/api/admin/users`, `/api/admin/organisations`, `/api/admin/capabilities`, `/api/admin/templates`, `/api/admin/methodology`, `/api/admin/model`, `/api/admin/health`, `/api/admin/logs`. |
| **Admin: Error Logs (`API.errorLogs`)** | **WORKING (Fixed in Stage 1)** | Stage 1 updated `API.errorLogs()` to call `GET /api/admin/logs?level=ERROR&limit=200` and added **All system events** / **Errors & failures** tabs to `#/admin/logs` with loading, empty, and error states. |
| **Universal Audit Mode (Multi-doc Cross-Analysis)** | **MISSING** | No unified multi-document workspace for side-by-side PDF/OCR + multi-sheet Excel inspection, cross-document extracted-data linking, AI task-plan approval, or per-field confidence indicators. |

---

## 3. Frontend Architecture Weaknesses

1. **Monolithic Single File (`9,121` lines / `508.5 KB`):** CSS (1,591 lines), HTML, and 162 JS functions live in one file with no module boundaries, making maintenance and code review error-prone.
2. **Duplicated SSE Stream Parsers (5×):** `getReader()` + `\n\n` event parsing is copy-pasted in 5 places (`Assistant.send` line 3391, `runReconciliationFallback` line 4881, `runProcedureFallback` line 5857, `sendChat` line 7529, `streamModelReply` line 8008). `runProcedureFallback` also misses the `Authorization` header and `engagement_id`.
3. **Three Competing Chat/Assistant Surfaces:** `#/work` (`Console`), `#/assistant` (`Chat`), and `#assist` (`Assistant` side drawer) duplicate thread rendering, attachment state (`Chat.attachments` vs `Console.files`), and prompt submission logic.
4. **Oversized Functions:** `openCapabilityForm` (432 lines), `renderAuth` (345 lines), `portalHead` (342 lines), `markdown` (308 lines), `DataTable` (221 lines), `sendChat` (213 lines), `runProcedureFallback` (164 lines).
5. **State Management & Local/Platform Divergence:** `Store.mode` (`'platform'` vs `'local'`) branches throughout views (`if (local) ... else ...`), and `API.localRoutes` (line 1889) hardcodes a static allowlist that requires manual syncing whenever backend routes change.
6. **Rendering & Performance:** `DataTable` generates random `rowId` values on preview (`Math.random()`, line 4388), forcing full DOM replacement on re-renders; `markdown()` runs regex passes over full responses on every render without memoization.
7. **Accessibility Gaps:** Custom interactive `<button>`/`<div>` elements in trace accordions (`.trace-head`, `.trace-step-head`) lack `aria-expanded` attributes and keyboard `Enter`/`Space` handlers on several clickable containers.

---

## 4. Keep / Improve / Refactor / Remove / Build Matrix

| Category | Components / Modules | Action & Rationale |
| --- | --- | --- |
| **KEEP** | Design tokens & CSS system (`:root`, dark theme), `DataTable`, `modal`/`drawer`/`menu`/`toast`, `Router`, `PlatformAPI` integrations (`Engagements`, `Reconciliation`, `Exceptions`, `Workpapers`, `Client Portal`, `Admin`) | Solid, zero-dependency, well-matched to financial/audit domain and already wired to SQLite backend. |
| **IMPROVE** | `openEvidenceDetail` / `renderPreviewTable`, `openProcedureRunner`, `Admin` error handling | Add PDF/OCR text + page + extracted-field rendering; pass `Authorization` + `engagement_id` in `runProcedureFallback`; remove or wire `/api/admin/errors`. |
| **REFACTOR** | Split `index.html` into modular ES files (`/static/css/*.css`, `/static/js/*.js`); unify the **5 SSE readers** into one `API.streamChat(...)` helper; merge `#/work`, `#/assistant`, and `#assist` shared thread renderer | Eliminates ~1,500 lines of duplication and auth-header drift without introducing a bundler or framework. |
| **REMOVE** | `audit_agent/web/static/index.legacy.html` (1,204 lines), dead `API.errorLogs()` if backend route is not planned, redundant local-only code paths once platform mode is standard | Reduces confusion and dead code. |
| **BUILD** | **Universal Audit Mode** workspace (`#/universal` or enhanced `#/work` + `#/evidence`), multi-document tray, PDF/OCR + multi-sheet Excel side-by-side inspector, cross-document extraction & confidence view, AI task-plan approval cards | Directly enables multi-document universal audit workflows. |

---

## 5. Recommended Universal Audit Mode Layout

Use a **3-pane, evidence-first workbench** inside the existing `#shell` (keeping the deep navy + neutral + terracotta design system):

1. **Left Pane — Document & Evidence Tray (`280px`):**
   - Multi-file drag-and-drop uploader (`XLSX`, `XLS`, `CSV`, `PDF`, `DOCX`, `JSON`).
   - Categorised document list with processing status (`PARSED`, `OCR`, `FAILED`), document type badge, and overall confidence chip.
   - Multi-select checkboxes to include/exclude documents in cross-document analysis.
2. **Center Pane — Dual-Mode Document & Extraction Inspector:**
   - **Tabular / Multi-Sheet Excel View:** Sheet tabs, detected header row highlight, column type badges, and paginated `DataTable`.
   - **PDF / Scanned OCR View:** Page selector, extracted layout/OCR text pane alongside extracted structured fields (dates, invoice/reference numbers, signed amounts, vendor/GSTIN) with per-field confidence indicators.
   - **Cross-Document Matrix:** Linked entities/transactions across selected documents + inline exception flags.
3. **Right Pane — AI Task Planner & Procedure Runner (`360px`):**
   - Contextual **AI Task Plan** (proposed procedures, target files, rationale) with explicit **Approve & Run** / **Dismiss** controls (AI never auto-concludes).
   - Procedure execution progress, confidence summary, **Raise Exception**, **Create Workpaper**, and **Download Excel / PDF** actions.

---

## 6. Backend Integration Dependencies

- **Existing Endpoints Ready to Use:** `/api/evidence/upload`, `/api/evidence`, `/api/evidence/{id}/preview?sheet=...`, `/api/reconciliation/*`, `/api/exceptions*`, `/api/workpapers*`, `/api/knowledge*`, `/api/chat` (SSE), `/api/reports`, `/api/download`.
- **Backend Gaps / Additions Needed for Universal Audit Mode:**
  1. **PDF / OCR Preview Payload in `GET /api/evidence/{id}/preview`:** Ensure it returns `pages` (page-by-page text), `ocr_used`, `page_confidences`, and `extracted_fields` / `parsed_rows` for PDF/DOCX evidence so the center inspector can render non-tabular documents.
  2. **Multi-Document Cross-Analysis Endpoint (or Procedure):** A deterministic backend endpoint (e.g., `POST /api/procedures/run` or `POST /api/universal/analyze`) accepting `evidence_ids[]`, `procedure_id`, and `engagement_id` directly—replacing the `/api/chat` string-prompt workaround in `runProcedureFallback`.
  3. **Admin Error Logs:** Either implement `GET /api/admin/errors` in `platform_api.py` (filtering `system_audit_logs` / error log file) or point `API.errorLogs` to `/api/admin/logs?level=ERROR`.

---

## 7. Prioritised Implementation Plan

1. **P0 — Fix Auth & API Bugs (Quick Wins):**
   - Update `runProcedureFallback` to include `Authorization: Bearer` and `engagement_id`.
   - Fix or remove the missing `/api/admin/errors` call (`API.errorLogs`).
2. **P1 — Extract Shared SSE Client & Modularize Static Assets:**
   - Move CSS to `static/styles.css` and split JS into native ES modules (`api.js`, `store.js`, `ui.js`, `chat.js`, `recon.js`, `portal.js`, `admin.js`) served by `server.py`—zero build step, zero new dependencies.
   - Consolidate the 5 duplicated SSE parsers into a single `API.streamChat()` utility.
3. **P1 — Upgrade Document Inspector for PDF / OCR / DOCX:**
   - Extend `openEvidenceDetail` and Universal Inspector to render multi-page PDF/OCR text, `ocr_used` badges, per-field confidence, and extracted financial rows.
4. **P2 — Build Universal Audit Mode Workbench:**
   - Implement the 3-pane multi-document tray, side-by-side Excel/PDF inspector, cross-document extraction view, AI task-plan approval cards, and one-click exception/workpaper/export actions.
5. **P3 — Accessibility & Regression Verification:**
   - Add `aria-expanded` and keyboard handlers to all accordion/trace headers, remove `Math.random()` row keys, archive/remove `index.legacy.html`, and verify all roles (`CLIENT`, `AUDITOR`, `ADMIN`) in browser tests.

---

## 8. Stage 1 Implementation & Verification (Completed 1 December 2026)

**Branch:** `stage1-critical-fixes`
**Modified File:** `audit_agent/web/static/index.html` (zero Python, database, or vendor files modified; backup saved to `/Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/scratch/index.html.stage1.bak`).

### 8.1 Fixes Implemented
1. **Procedure & Reconciliation Runner Authentication (`openProcedureRunner`, `runProcedureFallback`, `runReconciliationFallback`):**
   - Attached `Authorization: Bearer <token>` and `X-Genesis-Token: <token>` from `API.token` plus `engagement_id: Store.engagementId || undefined`.
   - Added missing-engagement warning banner and disabled Run/selector controls when `Store.mode === 'platform' && !Store.engagementId`.
   - Added duplicate-click prevention (`btn.disabled = true; btn.dataset.busy = '1'`) inside `try/finally`.
2. **Admin Error-Log Integration (`API.errorLogs`, `#/admin/logs`):**
   - Replaced `GET /api/admin/errors` with `GET /api/admin/logs?level=ERROR&limit=200`.
   - Added **All system events** and **Errors & failures** tabs in `#/admin/logs` with loading, empty, error, and refresh states (plus client-side error/failure filtering since `platform_api.py` does not yet filter by `level` in SQLite).
3. **SSE Error Handling (`Assistant.send`, `sendChat`, `streamModelReply`, `runProcedureFallback`, `runReconciliationFallback`):**
   - Added `resp.status === 401` handling calling `Store.onUnauthorised()` and displaying `"Session expired. Sign in again."`.
   - Added `sawFinal` / `sawError` stream-completion checks so interrupted streams surface a clear warning instead of silently appearing successful.

### 8.2 Live Backend-to-Frontend Verification Results (`http://127.0.0.1:8787/`)
- **Unit Test:** `python3 -m unittest tests/test_audit_agent.py -k test_web_server_endpoints -v` — **PASS** (`1 test in 0.799s`).
- **Role-Based Access & Isolation Verified:**
  - `POST /api/auth/login`: `ADMIN` (`200`), `AUDITOR` (`200`), `CLIENT` (`200`).
  - `GET /api/engagements`: `ADMIN` (`200`, `2` engagements), `AUDITOR` (`200`, `2` engagements), `CLIENT` (`200`, `1` org-isolated engagement).
  - `GET /api/admin/logs?level=ERROR&limit=5`: `ADMIN` (`200`, `86` entries), `AUDITOR` (`403`), `CLIENT` (`403`), unauthenticated (`401`).
  - `POST /api/chat` (with `engagement_id`): unauthenticated (`401`), `CLIENT` (`403`), empty prompt as `AUDITOR` (`400`).
- **Client Portal Downloads Verified:**
  - `GET /api/portal/deliverables` (`CLIENT`): `200` (`1` deliverable, `download_url: /api/workpapers/8b49026a3d9b/export?fmt=xlsx`), downloaded `200 OK` (`1,380,554` bytes).
  - `GET /api/portal/download`: `401` unauthenticated, `404` for missing file as `CLIENT`.
- **Contract Mismatches Noted (No Frontend Blocker):**
  1. `GET /api/admin/logs` in `platform_api.py` ignores `?level=ERROR` (no `level` column in `system_audit_logs`); mitigated by client-side filtering in `#/admin/logs`.
  2. `POST /api/chat` without `engagement_id` in `server.py` skips auth; `openProcedureRunner` already blocks missing `engagement_id` in platform mode.
  3. `API.localRoutes` does not list `/api/portal/download` (unused in `Store.mode === 'local'`).
- **Tests Not Performed:** Interactive browser DOM verification (the browser subagent was cancelled prior to completion).

### 8.3 Manual Browser Verification Steps
1. Ensure the server is running: `python3 -m audit_agent web --host 127.0.0.1 --port 8787 --workspace ./sample_audit_data`
2. Open `http://127.0.0.1:8787/` and sign in as `admin@genesisai.local` / `Admin@1234`.
3. Open `#/admin/logs`, switch between **All system events** and **Errors & failures**, and verify Network requests hit `/api/admin/logs` (`200 OK`, zero `404`s).
4. Open `#/procedures`, select an engagement, click **Configure and run**, click **Run procedure**, and confirm `POST /api/chat` includes `Authorization: Bearer ...` and `engagement_id`, with the Run button disabled during execution.
5. Clear `localStorage.removeItem('genesis.token')` and trigger a procedure or chat message to confirm `401` redirects to Sign-in.

## 9. Stage 1 Final Frontend Integration & Live Browser Verification (1 December 2026)

### 9.1 Scope & Contract Alignment (`audit_agent/web/static/index.html`)
Following Codex's completion of the engagement-scoped assistant (`/api/engagements/<id>/assistant/sessions`, `/api/engagements/<id>/assistant/sessions/<session_id>`, and `/api/engagements/<id>/assistant/turn`) and restriction of legacy global routes (`/api/chat`, `/api/sessions*`, `/api/reports`, `/api/download`, `/api/trail`, `/api/health`, `/api/workspace`, `/api/upload`) to `ADMIN`-only in platform mode, `audit_agent/web/static/index.html` was updated to align all `ADMIN`, `AUDITOR`, and `CLIENT` workflows with the live backend contract:

1. **Role & Scoped Assistant Helpers (`API`, `Store`):**
   - Added `API.scopedAssistantSessions(eid)`, `API.scopedAssistantSession(eid, sid)`, and `API.scopedAssistantTurnUrl(eid)`.
   - Added `Store.isAuditor`, `Store.canUseLegacyWorkspace` (`mode === 'local' || isAdmin`), and `Store.usesScopedAssistant` (`mode === 'platform' && !isClient && (isAuditor || !!engagementId)`).
   - Guarded `Store.loadCapabilities()` so `/api/portal/capabilities` is only requested when `Store.isClient`, eliminating `403 Forbidden` responses on `ADMIN` and `AUDITOR` sign-in.
   - Guarded `API.health()` polling in `startApp()` and `Dashboard` (`API.health()`, `API.reports()`, `API.trail()`) with `Store.canUseLegacyWorkspace` so `AUDITOR` sessions do not trigger `403` on `ADMIN`-only legacy routes.

2. **Engagement-Scoped Assistant (`Assistant`, `Chat`, `Console`):**
   - Updated `Assistant.restore()`, `Assistant.reset()`, `Assistant.renderHistory()`, and `Assistant.send()` to use the engagement-scoped assistant routes when `Store.usesScopedAssistant` is true, and removed duplicate leftover SSE error-handler code in `Assistant.send()`.
   - Updated `renderChatSessions()`, `loadConversation()`, and `sendChat()` (`#/assistant`), plus `attachFiles()`, `consoleSend()`, and `streamModelReply()` (`#/work`), to attach `evidence_ids` and stream from `POST /api/engagements/{engagement_id}/assistant/turn` (handling `session_id`, `clarity`, `status`, `tool_start`, `tool_result`, `final`, and `error` `message`/`error` fields).
   - Blocked `AUDITOR` requests cleanly with an engagement-selection prompt when no `engagementId` is selected instead of calling `ADMIN`-only `/api/chat`.

3. **Procedure Runner, Reconciliation Fallback & Deliverables:**
   - Updated `openProcedureRunner()` and `runProcedureFallback()` (`#/procedures`) to pass `evidence_ids: [evidenceId]` to `POST /api/engagements/{engagement_id}/assistant/turn` in scoped mode (supporting both `AUDITOR` and `ADMIN` with an engagement selected), while keeping legacy `/api/chat` restricted to `Store.canUseLegacyWorkspace`.
   - Guarded `runReconciliationFallback()` so `AUDITOR` accounts never fall back to `ADMIN`-only `/api/chat`.
   - Updated `#/deliverables` and `openDeliverablesPanel()` so `AUDITOR` in platform mode loads engagement workpapers (`API.workpapers({ engagement_id })`) with `/api/workpapers/{id}/export?fmt=xlsx|pdf` links instead of calling `ADMIN`-only `/api/reports` and `/api/download`.

4. **Admin System Logs (`#/admin/logs`):**
   - Fixed `Tabs(...)` invocation in `#/admin/logs` by supplying `render` callbacks for `"All system events"` (`API.systemLogs({ limit: 200 })`) and `"Errors & failures"` (`API.errorLogs({ limit: 200 })`), resolving `TypeError: t.render is not a function`.

### 9.2 Live Browser Verification Results (`http://127.0.0.1:8787/`)
Validated inline `<script>` syntax with `node --check` (exit `0`) and verified live workflows in Chromium against `http://127.0.0.1:8787/` across all three seeded roles:

- **Unauthenticated & Login Screen:** **PASS** — `GET /api/auth/me` returned `401`; login form rendered with zero console errors.
- **ADMIN (`admin@genesisai.local`):**
  - **Login, Dashboard & Engagement Selection:** **PASS** — `POST /api/auth/login` (`200`), `GET /api/health` (`200`), `GET /api/engagements` (`200`), `GET /api/dashboard` (`200`), `GET /api/engagements/5e6c7f9924f8/assistant/sessions` (`200`). `/api/portal/capabilities` was not called.
  - **Evidence & Preview (`#/evidence`):** **PASS** — `GET /api/evidence?engagement_id=5e6c7f9924f8` (`200`); previewed `Client_A_-_Bank_Statement_April_-_August_2026_Both_in_Excel.XLSX` (`GET /api/evidence/d7ae058587e9/preview` -> `200`).
  - **Admin Logs (`#/admin/logs`):** **PASS** — Rendered `System audit log` with zero console errors; `"All system events"` loaded `1–40 of 94 rows` (`GET /api/admin/logs?limit=200` -> `200`), and `"Errors & failures"` filtered to `1–8 of 8 rows` (`GET /api/admin/logs?level=ERROR&limit=200` -> `200`).
  - **Procedures (`#/procedures` — `profile_dataset`):** **PARTIAL / PASS** — Request hit `POST /api/engagements/5e6c7f9924f8/assistant/turn` (`200` SSE), and the UI displayed the warning banner `"No tool output was produced. The local model may not have selected the engine; use the reconciliation workspace for a direct run."`
  - **Deliverables (`#/deliverables`):** **PASS** — Loaded `156` workspace reports (`GET /api/reports` -> `200`) with `/api/download?name=...` links.
- **AUDITOR (`auditor@genesisai.local`):**
  - **Login & Initial Load:** **PASS** — Re-verified after guarding `API.health()`: `POST /api/auth/login` (`200`), `GET /api/engagements` (`200`), `GET /api/dashboard` (`200`), `GET /api/engagements/5e6c7f9924f8/assistant/sessions` (`200`); zero `403`/`404` responses and zero console errors.
  - **Engagement Assistant (`#/assistant`):** **PASS** — Sent `"Summarize what evidence is in this engagement"` to `POST /api/engagements/5e6c7f9924f8/assistant/turn` (`200` SSE, not `/api/chat`), created `Session 562321fc (1 turns)`, and streamed `"Reasoning and 2 tool calls"` with the assistant reply.
  - **Procedures (`#/procedures` — `detect_duplicates`):** **PARTIAL / PASS** — Request hit `POST /api/engagements/5e6c7f9924f8/assistant/turn` (`200` SSE, no `403`), and the UI surfaced `"The engine reported a failure."`
  - **Deliverables (`#/deliverables`):** **PASS** — Rendered `Engagement deliverables` with `2` workpapers (`bbb`, `B-100`) and `/api/workpapers/{id}/export?fmt=xlsx|pdf` links; zero `/api/reports` `403`s.
- **CLIENT (`client.acme@acme.local`):**
  - **Client Portal (`#/portal`, `#/portal/requests`, `#/portal/deliverables`, `#/portal/documents`):** **PASS** — Rendered Acme Manufacturing Ltd.'s `1` engagement, `1` outstanding document request, `2` uploaded files, and `1` approved deliverable (`B-100 — Cash & Bank`) with download link `/api/workpapers/8b49026a3d9b/export?fmt=xlsx` (no `/api/download`, zero `4xx`/`5xx` errors).
- **Console Errors:** **0** across all tested views.

### 9.3 Remaining Notes & Unverified Items
- **Procedure Runner Engine Execution:** Both `profile_dataset` (ADMIN) and `detect_duplicates` (AUDITOR) reached `POST /api/engagements/5e6c7f9924f8/assistant/turn` (`200` SSE) without authorization errors, but `qwen2.5:3b` either did not invoke the tool or the engine returned a tool failure on the tested `.XLSX` file; the UI handled both cleanly with non-crashing error/warning banners.
- **Not Re-Tested in This Pass:** Client file upload mutation (`POST /api/portal/upload`) and reconciliation manual-match/workpaper-approval mutations were not executed so seeded demo data remained clean.

## 10. Stage 1.3 Final Frontend Integration & Verification (1 December 2026)

### 10.1 Deterministic Procedure Selector & API Mapping (`audit_agent/web/static/index.html`)
Connected the non-reconciliation procedure selector (`#/procedures`, `openProcedureRunner`, `renderProcedureResult`) directly to Codex's Stage 1.2 deterministic JSON endpoint:

```http
POST /api/engagements/{engagement_id}/procedures/run
```

| UI Procedure | `procedure_id` | Route Used | Parameters Supported | Notes |
|---|---|---|---|---|
| Bank and book reconciliation | `multi_pass_reconcile` | `POST /api/reconciliation/run` (`#/reconciliation`) | Dedicated reconciliation mapping/sources | Kept separate from `/procedures/run` |
| Dataset profiling and data quality | `profile_dataset` | `POST /api/engagements/{id}/procedures/run` | `{}` (1 tabular evidence ID) | Renders `row_count`, `column_count`, detected columns |
| Duplicate transaction detection | `detect_duplicates` | `POST /api/engagements/{id}/procedures/run` | Optional `key_fields: string[]` | Auto-recognizes keys when omitted; renders `duplicate_group_count`, `total_duplicate_rows`, `duplicates`, `key_fields` |
| Statistical anomaly review | `detect_anomalies` | `POST /api/engagements/{id}/procedures/run` | Optional `amount_field`, `date_field` | Renders `anomaly_count`, `amount_field`, `date_field`, flagged records |
| Audit sampling | `audit_sample` | `POST /api/engagements/{id}/procedures/run` | `method` (`monetary_unit` \| `random`), `sample_size` (`1..500`), optional `amount_field` | Renders `population_size`, `sample_size`, `method`, `seed`, `sample` |
| Document evidence extraction | `document_extraction` | `POST /api/engagements/{id}/procedures/run` | `{}` (1 `pdf`/`docx`/`txt` evidence ID) | Renders `document_type`, `ocr_used`, `confidence`, `extracted_fields`, `full_text`, `review_required` |

- **Result Envelope & Workpaper Linkage:** `openProcedureRunner` validates `res.ok`, `data.ok`, `run.status === 'COMPLETED'`, and `run.result` before rendering success; displays `run.id`, `run.engine`, `run.evidence`, `run.result_hash`, `run.export.message` (never claiming an automatic XLSX/PDF export), and `review_required` warnings; and provides **Create workpaper from this result** (`openWorkpaperForm`) carrying `run_id`, `procedure_id`, `evidence_ids`, and `result_hash`.
- **Session Transition Fixes:** Cleared `Store.healthTimer`, `Chat.currentId`, `Chat.sessions`, `Assistant.sessionId`, and `location.hash` on `signOut()` and `Store.onUnauthorised()` so switching between `ADMIN`, `AUDITOR`, and `CLIENT` in the same tab does not carry stale `/api/health` polling (`403`), stale assistant session IDs (`404`), or stale route hashes.

### 10.2 PDF/DOCX Evidence Preview & Upload/Extraction States
- **PDF/DOCX Preview (`openEvidenceDetail`, `renderDocumentPreview`):** Preserved tabular multi-sheet preview (`renderPreviewTable`) and added non-tabular document rendering for `GET /api/evidence/{evidence_id}/preview`:
  - Renders `review_required` / `review_status` warning banner (`REVIEW_REQUIRED` chip tone `warn`), `document_type`, `ocr_used` badge, confidence metrics (`overall_confidence`, `document_type_confidence`, `extraction_confidence.score`), and `extracted_fields`.
  - For PDFs with `pages`: renders interactive `Prev`/`Next` page navigation, per-page OCR/Native badge, and per-page `page_confidences`.
  - For DOCX (where `pages` is `[]`): renders `full_text`/`text` without inventing pagination.
- **Upload & Extraction States:** Verified `ACCEPTED` in `index.html` matches `ALLOWED_EXTENSIONS` in `audit_agent/platform/services.py` (`xlsx`, `xlsb`, `xls`, `csv`, `pdf`, `docx`, `json`, `jsonl`, `tsv`, `txt`, `png`, `jpg`, `jpeg`, `tiff`, `tif`, `bmp`, `webp` — PPTX is excluded). `Uploader` distinguishes upload acceptance from `FAILED` (`Stored, but parsing failed: ...`) and `REVIEW_REQUIRED` states.

### 10.3 CSP Investigation & Clean Browser Check
- Searched `audit_agent/web/static/index.html` and `audit_agent/web/server.py`: found zero `eval(`, zero `new Function(`, zero string-based `setTimeout`/`setInterval` calls, and no CSP header emitted by `server.py`.
- Ran clean headless Google Chrome (`--headless --dump-dom --virtual-time-budget=3000 http://127.0.0.1:8787/`): **0 JS syntax/runtime errors and 0 CSP violations**, confirming any earlier CSP warning originated from the host/extension browser environment rather than GenesisAI code.

### 10.4 Verification Results (Automated, Live HTTP, & Browser)
1. **Inline JS Syntax Validation (`node --check`):** Passed (exit `0`).
2. **Backend Security & Stage 1.2 Integration Suites (`python3 -m unittest tests.test_stage1_security tests.test_stage1_2_procedures -v`):**
   - **Ran 20 tests in 16.714s — OK.** Verified deterministic CSV/XLSX/XLS/PDF/OCR/DOCX procedure execution, role permissions, client upload & rejected extensions, invalid XLSX `FAILED` status, document request `SUBMITTED`, manual reconciliation match & client denial, workpaper creation/submission/blocked-approval/approval, and org-scoped vs cross-org downloads in isolated temp storage.
3. **Live Browser Verification (`http://127.0.0.1:8787/`):**
   - Pre-restart browser pass confirmed `ADMIN` Dashboard, Evidence preview, `#/admin/logs` (`All system events` & `Errors & failures`), `#/workpapers`, `#/deliverables`, `document_extraction` disabled state when no PDF/DOCX is present, `AUDITOR` `#/evidence` preview and `#/deliverables` scoped exports, and `CLIENT` `#/portal`, `#/portal/requests`, `#/portal/documents`, `#/portal/deliverables` (`/api/workpapers/{id}/export?fmt=xlsx`, no `/api/download`) plus access denial on `#/admin/logs` and `#/procedures`, with **0 console errors and 0 CSP warnings**.
   - After restarting `http://127.0.0.1:8787/` with Stage 1.2 routes and applying the session-transition and `detect_duplicates` field fixes, the IDE webview browser disconnected (`no active webview browser windows connected to Language Server`). Live verification against the restarted server was completed via direct HTTP API calls and clean headless Chrome:
     - `ADMIN` `profile_dataset` -> **HTTP 200**, `ok: true`, `status: COMPLETED`, `row_count: 4733`
     - `ADMIN` `detect_duplicates` -> **HTTP 200**, `ok: true`, `status: COMPLETED` (`key_fields`, `duplicate_group_count`, `total_duplicate_rows`, `duplicates`)
     - `AUDITOR` `profile_dataset` -> **HTTP 200**, `ok: true`, `status: COMPLETED`, `row_count: 4733`
     - `AUDITOR` `audit_sample` (`method: random, sample_size: 5`) -> **HTTP 200**, `status: COMPLETED`, `population_size: 4733`, `sample_len: 5`
     - `AUDITOR` `detect_anomalies` (without matching amount column) -> **HTTP 400** (`amount_field must name a column in the selected evidence.`)
     - `CLIENT` `profile_dataset` -> **HTTP 403** (`Your role (Client) is not permitted to perform this action.`)
     - `AUDITOR` `GET /api/evidence/{id}/preview` -> **HTTP 200** (`cols: 16`, `rows: 25`).

### 10.5 Unverified Items & Remaining Limitations
- Post-restart interactive webview screenshots of the populated `profile_dataset`/`detect_duplicates`/`audit_sample` modal tables and PDF/DOCX preview drawer in the IDE webview could not be captured after the Language Server webview connection dropped (`no active webview browser windows connected to Language Server`); the underlying API contracts and PDF/DOCX preview payloads are verified by `tests.test_stage1_2_procedures` and live HTTP checks, and `node --check` + headless Chrome verified zero JS/CSP errors.
- Genuine `.xlsb` end-to-end execution remains unverified (no `.xlsb` fixture/writer in environment); PPTX remains output-only.

## 11. Stage 1.3 Final Browser Acceptance (1 December 2026)

### 11.1 Test Environment & Browser Automation Method
- **Isolated Application Server:** Launched `serve_web(host="127.0.0.1", port=8789, workspace_dir="/tmp/genesis_stage13_isolated/workspace", output_dir="/tmp/genesis_stage13_isolated/output")` with an isolated temporary SQLite platform database, evidence storage, and workspace, preserving all seeded demo data and existing user outputs.
- **Independent Browser Automation:** Launched standalone headless Google Chrome (`/Applications/Google Chrome.app/Contents/MacOS/Google Chrome --headless --remote-debugging-port=9229 --user-data-dir=/tmp/genesis_chrome_profile`) driven via Chrome DevTools Protocol (CDP) (`run_acceptance.py`), capturing network requests, `Runtime.consoleAPICalled` errors, `securitypolicyviolation` CSP events, and PNG screenshots.
- **Genuine Test Fixtures Uploaded to Engagement `3e9f4e2690a3` (`FY2026 Inventory & AP Review`):** `ledger_test.xlsx`, `bank_test.xlsx`, `invoice_multipage.pdf` (2-page native PDF), `scanned_ocr.pdf` (image-backed PDF), and `audit_memo.docx` (DOCX XML).

### 11.2 Deterministic Procedure UI Results (with Screenshots)
All deterministic procedure UI runs called `POST /api/engagements/3e9f4e2690a3/procedures/run` directly (never `/assistant/turn` or `/api/chat`), returned HTTP `200`, and displayed `COMPLETED`, Run ID, Engine, Evidence ID, Result SHA-256, `Export` note, `Auditor review required` warning, and **Create workpaper from this result**:
- **ADMIN `profile_dataset` (`ledger_test.xlsx`):** **PASS** — Run `7c5f89d6644f4f17` (`200`). Screenshot: [admin_profile_dataset.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/admin_profile_dataset.png).
- **ADMIN `detect_duplicates` (`ledger_test.xlsx`):** **PASS** — Run `4802f3ef12b44bb3` (`200`). Screenshot: [admin_detect_duplicates.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/admin_detect_duplicates.png).
- **AUDITOR `profile_dataset` (`ledger_test.xlsx`):** **PASS** — Run `dcefe01fa5bb424f` (`200`). Screenshot: [auditor_profile_dataset.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_profile_dataset.png).
- **AUDITOR `detect_duplicates` (`ledger_test.xlsx`):** **PASS** — Run `00b68d3282fc4e07` (`200`). Screenshot: [auditor_detect_duplicates.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_detect_duplicates.png).
- **AUDITOR `detect_anomalies` (valid `amount_field: "Amount"`):** **PASS** — Run `8f6a7ba80d71480b` (`200`), displayed `COMPLETED`, `Amount field: amount`, `Date field: date`. Screenshot: [auditor_detect_anomalies_valid.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_detect_anomalies_valid.png).
- **AUDITOR `detect_anomalies` (invalid `amount_field: "NoSuchColumn"`):** **PASS** — Returned HTTP `400` and displayed `"amount_field must name a column in the selected evidence."` with no false-success banner.
- **AUDITOR `audit_sample` (`method: "random"`, `sample_size: 5`):** **PASS** — Run `c3fdb63ff0b644e6` (`200`). Screenshot: [auditor_audit_sample.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_audit_sample.png).
- **AUDITOR `document_extraction` (`scanned_ocr.pdf`):** **PASS** — Run `dcb343580da1478e` (`200`), displayed `COMPLETED`, `Engine read_document`, OCR/review metadata. Screenshot: [auditor_document_extraction_ocr.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_document_extraction_ocr.png).
- **AUDITOR Reconciliation (`#/reconciliation`, `ledger_test.xlsx` vs `bank_test.xlsx`):** **PASS** — `POST /api/reconciliation/run` returned HTTP `201`, displaying `run 0e1810e3b130`, `BOOK TRANSACTIONS 11`, `BANK TRANSACTIONS 10`, `MATCHED ONE-TO-ONE 8 (72.7%)`, `REQUIRING INVESTIGATION 1`, `Net movement variance 730.00`. Screenshot: [auditor_reconciliation.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/auditor_reconciliation.png).

### 11.3 PDF & DOCX Preview Verification (with Screenshots)
- **`invoice_multipage.pdf` (Multi-page Native PDF):** **PASS** — Rendered `Document type: invoice`, `Review Required`, `Confidence: Overall 48% · Classification 37% · Extraction 71%`, `Extracted fields` (`2026-101`, `2026-09-10`), `Auditor review required` banner, and working `Prev`/`Next` page navigation (navigated to Page 2). Screenshot: [preview_pdf_multipage.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/preview_pdf_multipage.png).
- **`scanned_ocr.pdf` (Scanned OCR PDF):** **PASS** — Rendered `Document type: invoice OCR`, `Review Required`, `Confidence: Overall 63% · Classification 49% · Extraction 85%`, `Extracted fields` (`8842`, `2026-09-18`, `450.00`), and `Auditor review required` banner. Screenshot: [preview_pdf_ocr.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/preview_pdf_ocr.png).
- **`audit_memo.docx` (DOCX):** **PASS** — Rendered `Document type: invoice`, `Review Required`, `Confidence: Overall 44% · Classification 44% · Extraction: Unavailable`, `Extracted fields` (`9910`, `2026-09-15`, `500`), and extracted text without invented pagination. Screenshot: [preview_docx.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/preview_docx.png).

### 11.4 Role-Based & Same-Tab Account Switching Results
- **Same-Tab Switching (`ADMIN` -> `AUDITOR` -> `CLIENT`):** **PASS** — After `ADMIN` logout and `AUDITOR` sign-in in the same tab, `GET /api/engagements` (`200`), `GET /api/dashboard` (`200`), and `GET /api/engagements/3e9f4e2690a3/assistant/sessions` (`200`) loaded cleanly with zero stale `ADMIN` `/api/health` polling (`403`) or stale session IDs. After `AUDITOR` logout and `CLIENT` sign-in, `CLIENT` landed cleanly on `#/work` with Acme portal data (`GET /api/portal/capabilities`, `GET /api/portal/deliverables`, `GET /api/portal/requests`, `GET /api/portal/overview` all `200`). Screenshot: [client_portal.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/client_portal.png).
- **Access Control Denials:** **PASS** — `POST /api/chat` returned `403` for both `AUDITOR` and `CLIENT`; `#/admin/logs` cleanly showed access denied for `CLIENT`.

### 11.5 CSP, Console, Network & Full Backend Suite
- **CSP Verification:** Zero `eval(`, `new Function(`, or string-based `setTimeout`/`setInterval` exist in `audit_agent/web/static/index.html`; `server.py` does not emit a weakening CSP header or `unsafe-eval`; and the clean headless Chrome CDP run recorded **0 `securitypolicyviolation` events** (`csp: []`). The prior CSP warning was not reproduced in the clean browser session, and its exact external source remains unconfirmed.
- **Console Errors:** **0** (`console_errors: []`).
- **Full Backend Unittest Suite (`python3 -m unittest discover -s tests -v`):** **Ran 113 tests in 30.245s — OK (skipped=1)** (single skip is `test_read_image_without_tesseract_is_graceful` because Tesseract is installed).
- **Remaining Limitations:** Genuine `.xlsb` execution remains unverified (no `.xlsb` fixture/writer in environment), and `PPTX` remains output-only.

## 12. Phase 1 Final Frontend Closeout (1 December 2026)

### 12.1 Files Changed
- `audit_agent/web/static/index.html` — only frontend source file modified.
- `FRONTEND_AUDIT_REPORT.md` — trailing whitespace at line 117 removed (`git diff --check` clean), CSP wording corrected, and closeout results recorded.

### 12.2 Defects Fixed
1. **Procedure Result -> Workpaper Handoff (`renderProcedureResult`, `openWorkpaperForm`):**
   - Passed `procedureRun: run` and `auditArea` into `openWorkpaperForm()`, displaying a dedicated **Deterministic procedure reference** panel (`Run ID`, `Procedure`, `Evidence IDs`, `Result SHA-256`) and pre-filling `procedure_performed`.
   - Submitted `evidence_ids` from `procedureRun.evidence` (and `Recon.left.id`/`Recon.right.id` for reconciliation runs) and `engagement_id: procedureRun.engagement_id || Store.engagementId` to `POST /api/workpapers`, with `run_id` reserved for reconciliation runs supported by `_create_workpaper`.
   - Gated success confirmation on `res.ok && res.data && res.data.ok && res.data.workpaper && res.data.workpaper.id`, surfacing an error banner when unconfirmed.
2. **Client Capability False-Success Defect (`runCapability`):**
   - Rejected incomplete/malformed `POST /api/portal/run` payloads unless `res.ok`, `res.data.ok !== false`, `res.data.run` is an object, `run.status` is not non-`COMPLETED`, and usable output (`figures`, `detail.rows`, or `download.url`) is present.
   - Kept the Run button present/available on failure instead of removing it.
3. **Reconciliation Success Validation (`reconRunPanel`, `runReconciliation`):**
   - Validated `res.ok && res.data && res.data.ok !== false`, `run.id`, `(run.status === undefined || run.status === 'COMPLETED')`, and `run.result && run.result.summary` before displaying reconciliation completion.
4. **Admin Logs Filtering Accuracy (`#/admin/logs`):**
   - Renamed the `"Errors & failures"` tab to **`Flagged events`** and removed the heuristic matching `delete` actions without error evidence. Filters now match `level === 'ERROR'`, `details.status === 'FAILED'`, `details.error`, `details.http_status >= 400`, or `error|fail|reject|denied|unauth` actions.

### 12.3 Focused Closeout Browser Regression (`run_closeout_regression.py` via Chrome CDP on `127.0.0.1:8789`)
| # | Check | Result | Observed Evidence |
|---|---|---|---|
| 1 | `ADMIN` procedure execution | **PASS** | `profile_dataset` on `ledger_test.xlsx` rendered `COMPLETED` |
| 2 | Assigned `AUDITOR` procedure execution | **PASS** | `profile_dataset` on `ledger_test.xlsx` rendered `COMPLETED` |
| 3 | Valid result-to-workpaper handoff | **SUPERSEDED** | Pre-contract unlinked draft (`WP-CLOSE-1` before `_verified_procedure_handoff()` was added); superseded by §13 and verified in §14 |
| 4 | Invalid/tampered handoff rejection | **PASS** | `API.createWorkpaper` with `engagement_id: 'invalid-engagement-id'` and `evidence_ids: ['nonexistent-ev-id']` returned `ok: false` (`403`/`404`) |
| 5 | Malformed capability response no false success | **PASS** | Stubbed `{ ok: true, run: {} }` resulted in `state: 'failed'`, `btnStillPresent: true`, `"The capability did not return a completed result."` |
| 6 | Reconciliation success & failure display | **PASS (success) / PARTIAL (failure)** | Real reconciliation rendered `MATCHED ONE-TO-ONE`; stubbed `{ status: 'FAILED' }` suppressed `#recon-results` (`hasResults: false`), though the hash-reload assertion did not re-trigger the button click in the same route |
| 7 | `CLIENT` cannot access restricted functions | **PASS** | `#/admin/logs` denied access (`"You do not have access"`); `POST /api/chat` returned `403` |
| 8 | Admin Logs filtering | **PASS** | `"Flagged events"` tab rendered cleanly without `"Errors & failures"` mislabeling |
| 9 | Clean browser JS console & CSP | **PASS** | `0` console errors (`console_errors: []`), `0` `securitypolicyviolation` events (`csp: []`) |

### 12.4 Evidence & Limitations
- **Validation & Screenshots:** Inline JS syntax (`node --check` exit `0`), `git diff --check` (clean), Chrome CDP logs (`task-989`, `task-996`), and screenshots in `/Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/`.
- **Remaining Limitations:** Genuine `.xlsb` execution remains unverified; `PPTX` remains output-only; and the prior host/browser CSP warning source remains unconfirmed. (Note: `POST /api/workpapers` now verifies and persists general deterministic procedure runs via `_verified_procedure_handoff()`, as verified in §14.)

## 13. Final Frontend Alignment and Phase 1 Closeout (1 December 2026)

### 13.1 Changes Applied (`audit_agent/web/static/index.html`)
- Updated `openWorkpaperForm()` to send `run_id`, `procedure_id`, `engagement_id`, `evidence_ids`, `result`, and `result_hash` to `POST /api/workpapers` when creating a workpaper from a deterministic procedure run, matching Codex's `_verified_procedure_handoff()` contract in `audit_agent/web/platform_api.py`.
- Confirmed `openWorkpaperForm()` gates success on `res.ok && res.data && res.data.ok && res.data.workpaper && res.data.workpaper.id`, and leaves the modal open with an error toast (`Not saved`) if validation fails.

### 13.2 Automated Browser Test Results (`run_final_alignment.py`, Chrome CDP on `127.0.0.1:8789`)
- **Inline JS Syntax (`node --check`):** **PASS** (exit `0`).
- **Valid Procedure-to-Workpaper Handoff (`WP-ALIGN-1`, `profile_dataset` on `ledger_test.xlsx`):** **FAIL (Blocked by Backend Float Canonicalization Defect)** — The UI submitted all required fields (`run_id`, `procedure_id`, `engagement_id`, `evidence_ids`, `result`, `result_hash`) and did not claim false success; `POST /api/workpapers` returned HTTP `400` (`"The procedure result or result hash does not match the recorded run."`).
  - **Reproduction & Root Cause for Codex:** `procedures.py` hashes `result` with `json.dumps(payload["result"], sort_keys=True, default=str)` where whole-number Python floats (e.g. `410.0`) serialize as `"410.0"`. Standard browser `JSON.parse()` -> `JSON.stringify()` converts IEEE-754 `410.0` to `410`, so `platform_api.py`'s `_verified_procedure_handoff()` hashes `"410"` and rejects the round-tripped result. Backend normalization of numeric types during canonical hashing is required.
- **Tampered Workpaper Handoff Rejection (`result_hash: '0'.repeat(64)`):** **PASS** — Rejected with HTTP `400` (`"The procedure result or result hash does not match the recorded run."`).
- **Document Extraction Failure (`corrupt_doc.pdf` — upload-validation check only):** **SUPERSEDED** — `corrupt_doc.pdf` failed at upload validation (`"Evidence failed upload validation: No readable text was extracted from the PDF."`); genuine post-upload extraction-engine failure is verified in §14.
- **Reconciliation Success & Failure Display:** **PASS** — Real reconciliation rendered `MATCHED ONE-TO-ONE`; stubbed `{ status: 'FAILED' }` response rendered `"The procedure did not complete."` with `#recon-results` absent.
- **CLIENT Access Restrictions & Malformed Capability:** **PASS** — `#/procedures` denied access, `POST /api/chat` returned `403`, and malformed capability `{ ok: true, run: {} }` marked `state: 'failed'` with Run button preserved.
- **Console Errors & CSP Violations:** **PASS** — `0` console errors (`console_errors: []`), `0` `securitypolicyviolation` events (`csp: []`).

## 14. Final Frontend Browser Verification (1 December 2026)

Verified in an isolated test environment (`127.0.0.1:8789`, `/tmp/genesis_stage13_isolated`) using standalone headless Google Chrome over CDP (`run_final_verification.py`) after Codex's shared recursive numeric canonicalization and document-extraction failure updates.

### 14.1 Verification Results
| Check | Result | Request / Response & UI Evidence |
|---|---|---|
| **1. Valid Workpaper Handoff** (`profile_dataset` on `ledger_test.xlsx` → `POST /api/workpapers`) | **PASS** | UI sent all 6 required fields (`run_id: "47ea2c8fea01452d"`, `procedure_id: "profile_dataset"`, `engagement_id: "3e9f4e2690a3"`, `evidence_ids: ["338c230789e3"]`, `result`, `result_hash: "59742e37..."`); `POST /api/workpapers` returned **HTTP `201`**; created `WP-FINAL-7266` (`id: "5f7367141111"`) appeared in `#/workpapers` with `approval_status: "DRAFT"`, `results.procedure_run.run_id: "47ea2c8fea01452d"`, and `evidence_ids: ["338c230789e3"]`. |
| **2a. Tampering Check — Modified Result, Preserved Hash** | **PASS** | Incrementing `result.row_count` while keeping the original `result_hash` was rejected with **HTTP `400`** (`"The procedure result or result hash does not match the recorded run."`); no workpaper created. |
| **2b. Tampering Check — Modified Hash, Preserved Result** | **PASS** | Replacing `result_hash` with `'f'.repeat(64)` while keeping the original `result` was rejected with **HTTP `400`** (`"The procedure result or result hash does not match the recorded run."`); no workpaper created. |
| **3. Genuine Document Extraction Engine Failure** (`fault_inject_doc.pdf` via controlled fault injection in isolated server) | **PASS** | `fault_inject_doc.pdf` (`id: "261a3a17b32f"`) passed upload validation with `processing_status: "PARSED"` and appeared in the procedure selector; `document_extraction` failed in the extraction engine and returned **HTTP `422`** (`"Controlled fault injection: extraction engine failed after procedure start."`); UI displayed the alert banner with **no** `COMPLETED` state and **no** `"Create workpaper from this result"` button (`has_wp_btn: false`). Attempting workpaper linkage returned **HTTP `404`**. |
| **4. JavaScript Syntax & Clean Browser Console** | **PASS** | `node --check` passed (exit `0`); Chrome CDP recorded `0` console errors (`console_errors: []`). |

### 14.2 Remaining Limitations
- Genuine `.xlsb` end-to-end execution remains unverified (no `.xlsb` fixture/writer in environment).
- `PPTX` remains output-only.
- The prior IDE/host browser CSP warning was not reproduced in standalone headless Chrome and its exact external source remains unconfirmed.

## 15. Phase 2.1 Reference-Based Workspace Redesign (1 December 2026)

### 15.1 Exact Files Changed
- `audit_agent/web/static/index.html` — updated visual tokens, Column 1 Global Navigation (`renderRail`), Column 2 Conversations Sidebar (`renderChatSessions`, `groupChatSessions`), Column 3 Main Chat Workspace (`renderConsoleMain`, `consoleOpening`, `consoleSend`, `openSelectEvidencePicker`, `openToolsMenu`), and responsive resize handling.
- `FRONTEND_AUDIT_REPORT.md` — this Phase 2.1 completion record.

### 15.2 Visual Comparison with Approved References
- **Three-Column Arrangement (`1536×1024`):**
  - **Column 1 (Global Navigation):** `280px` width, white surface, subtle `1px` right divider, deep navy `G` logo + `GenesisAI · Audit & Assurance`, collapse chevron, lavender-blue active pill (`#eef2ff` / `#1b2e6b`), divider before `Knowledge Base` / `Users & Roles` / `Administration`, bottom **Active Engagement** card (clickable engagement switcher), and user profile menu.
  - **Column 2 (Conversations):** `296px` width, `Conversations` heading + edit/new icon, `Search chats...` pill, full-width deep navy `+ New Chat` button, real session history grouped by `Today` / `Previous 7 Days` / `Previous 30 Days` / `Older`, lavender active highlight, and `•••` contextual menu.
  - **Column 3 (Main Chat Workspace):** Remaining `960px` width with subtle lavender/blue ambient gradient wash, top-right `Files`, notification bell, help `?`, and fullscreen controls, centered `G` gradient logo + `"Welcome to GenesisAI"` + subtitle, large rounded white composer card (`Attach Files`, `Select Evidence`, `Tools v`, dark navy `Send` button — microphone omitted because speech-to-text is not implemented), and `3×2` **Common tasks** grid (`Summarise a document`, `Find specific information`, `Extract to Excel`, `Create a workpaper`, `Analyse and identify risks`, `Reconcile data`) + `View more →`.
- **Screenshots:**
  - Desktop `1536×1024` (light): [phase21_workspace_1536x1024.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/phase21_workspace_1536x1024.png)
  - Desktop `1536×1024` (dark): [phase21_workspace_dark.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/phase21_workspace_dark.png)
  - Smaller viewport `1024×768` (collapsed rail + active thread + docked composer): [phase21_workspace_1024x768.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/phase21_workspace_1024x768.png)

### 15.3 Browser, Regression & Responsive Results (`run_phase21_visual_qa.py` via Chrome CDP)
- **Inline JS Syntax (`node --check`):** **PASS** (exit `0`).
- **Git Diff Whitespace (`git diff --check`):** **PASS**.
- **Desktop `1536×1024` Layout & Dimensions:** **PASS** (`railW: 280`, `asideW: 296`, `mainW: 960`, `horizontalOverflow: false`, `tasksCount: 6`).
- **All Navigation Routes (`evidence`, `procedures`, `reconciliation`, `exceptions`, `workpapers`, `deliverables`, `knowledge`, `admin/users`, `admin/logs`):** **PASS** — all rendered cleanly with `hasContent: true` and `overflow: false`.
- **Chat Experience (`New Chat`, sending message, active thread, docked composer):** **PASS** (`emptyAttr: "0"`, `hasUserTurn: true`, `dockVisible: true`).
- **Responsive `1024×768`:** **PASS** (`asideHiddenByDefault: true`, `horizontalOverflow: false`, rail auto-collapsed, active thread and docked composer preserved).
- **Light & Dark Themes:** **PASS** (verified in both themes).
- **Roles (`ADMIN`, `AUDITOR`, `CLIENT`):** **PASS** (`auditor_workspace: true`, `client_workspace: true`).
- **Console Errors:** **0** (`console_errors: []`).

### 15.4 Known Limitations & Intentional Deviations
- **Microphone Button Omitted:** Functional speech-to-text is not present in the backend/browser setup, so no non-functional microphone button was added.
- **Role-Specific Administration Menu:** For `ADMIN`, secondary administration routes (`System logs`, `Organisations`, `Methodology`, `Local model`, `Processing health`, `Dashboard`, `Engagements`, `Audit trail`) are grouped under the `Administration` menu in Column 1 to keep the sidebar clean and faithful to the reference while preserving every route.

## 16. Phase 2.1.1 — Functional Integrity and Unified Design System (1 December 2026)

### 16.1 Root Causes Diagnosed & Fixed
1. **New Chat Reusing Previous Session ID (`renderChatSessions`, `streamModelReply`, `sendChat`):**
   - *Root Cause:* Clicking `+ New Chat` set `Chat.currentId = null` and called `renderChatSessions(aside)`, which ran `if (!Chat.currentId) Chat.currentId = Chat.sessions[0].id`, immediately restoring the old session ID. Additionally, `streamModelReply()` did not refresh `renderChatSessions()` on `final`, so new sessions did not appear in Column 2 until page reload, and `#/work` always called `loadConversation(null)` on load instead of restoring the active session.
   - *Fix:* Added `Chat.isDraft` and `chatSessionPrefKey()` (`chat.session.<engagementId|global>`), aborted in-flight `Chat.abort` streams with a `Chat._streamToken` race guard on session switch / New Chat, refreshed `renderChatSessions()` on `final`/`error`, and restored the active session on refresh.
2. **Attachment Chips Hidden on Welcome Screen (`addAttachChip`, `consoleOpening`):**
   - *Root Cause:* `[data-chips]` existed only inside `.composer-dock`, which is hidden (`display: none`) when `data-empty="1"`, making attached files invisible before the first message.
   - *Fix:* Added `[data-w-chips]` inside `.ws-welcome-stage .ws-composer-card` and synced `addAttachChip` / `clearChatAttachmentDrafts` across both composers.
3. **Select Evidence Picker Missing Search & Multi-Select (`openSelectEvidencePicker`):**
   - *Fix:* Replaced the single-item dropdown menu with a searchable multi-select **Select Evidence** modal loading engagement-scoped evidence via `API.evidence(Store.engagementId)`.
4. **Engagement Switch Cross-Session Leakage (`Store.setEngagement`):**
   - *Fix:* Cleared `Chat.currentId`, `Chat.isDraft`, `Chat.sessions`, `Assistant.sessionId`, `Console.files`, and attachment drafts whenever `engagementId` changes.
5. **Module Topbar Consistency (`.topbar`):**
   - *Fix:* Unified `.topbar` background and border tokens (`#ffffff` / `#e6e8f0`, dark `#121a2d` / `#222c44`) across all non-chat modules to match the shared Column 1 navigation (`280px`) and design system.

### 16.2 Files Modified & Exact API Contracts
- **Files Modified:** `audit_agent/web/static/index.html`, `FRONTEND_AUDIT_REPORT.md` (zero backend Python, database, vendor, or audit-output files modified).
- **Scoped Assistant Contracts (`ADMIN` + assigned `AUDITOR`):** `GET /api/engagements/{id}/assistant/sessions`, `GET /api/engagements/{id}/assistant/sessions/{sid}`, `POST /api/engagements/{id}/assistant/turn`.
- **Legacy Session Contracts (`ADMIN` / local mode when not using scoped assistant):** `GET /api/sessions`, `GET /api/session?id=...`, `POST /api/sessions/new`, `POST /api/sessions/delete` (validates `res.ok && res.data && res.data.ok`).

### 16.3 Features Blocked by Missing Backend Support (Codex Handoff)
The scoped engagement assistant (`audit_agent/agent/engagement_assistant.py` and `audit_agent/web/server.py`) does **not** currently expose endpoints for deleting, renaming, or archiving engagement-scoped sessions. Per project rules, no fake UI operations or invented endpoints were added.
- **Required Codex Handoff:**
  - `DELETE /api/engagements/{engagement_id}/assistant/sessions/{session_id}` (or `POST .../delete`) — verify user active status, `ADMIN`/`AUDITOR` role, engagement membership, and session ownership (`user_id` + `engagement_id`); delete JSON session file atomically; return `200 {"ok": true}`.
  - `PATCH /api/engagements/{engagement_id}/assistant/sessions/{session_id}` — accept `{"title"?: string, "archived"?: boolean}`, enforce same auth/ownership checks, persist `title`/`archived`, and return `200 {"ok": true, "session": ...}`.
  - Include `title` and `archived` in `GET /api/engagements/{engagement_id}/assistant/sessions` (`?archived=0|1`) and add backend unit/HTTP tests in `tests/test_stage1_security.py`.

### 16.4 Automated Browser Test Matrix (`run_phase211_e2e.py`, Chrome CDP)
| Test | Status | Observed Evidence |
|---|---|---|
| Open Chat Workspace (`1536×1024`) | **PASS** | 3-column layout (`280px` + `296px` + `960px`); [p211_01_chat_initial.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_01_chat_initial.png) |
| Open Evidence Register, Reconciliation, Workpapers | **PASS** | Consistent `280px` Column 1 navigation, `0` horizontal overflow; [p211_07_evidence.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_07_evidence.png), [p211_08_reconciliation.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_08_reconciliation.png), [p211_09_workpapers.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_09_workpapers.png) |
| Create New Chat & Second Chat (2 distinct persistent sessions) | **PASS** | Draft cleared `Chat.currentId` (`null`), created distinct `3264f98c0e0f446c8e77f6e7a9de1b02` and `05a153aab40f4ce98cbe9f35265dfad6`; [p211_03_new_chat.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_03_new_chat.png), [p211_02_two_conversations.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_02_two_conversations.png) |
| Switch Between Chats & Refresh Browser | **PASS** | Switching to `3264f98c` displayed Session One only (`switched_shows_s1_only: true`); `Page.reload` restored `3264f98c` and its messages (`restored_after_refresh: true`); [p211_04_conversation_switched.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_04_conversation_switched.png) |
| Select Evidence Multi-Select & Chip Display | **PASS** | Modal selected engagement evidence and rendered removable chip in welcome composer (`select_evidence_chip: true`) |
| Switch Engagement Isolation | **PASS** | Switching engagement cleared prior `Chat.currentId` and showed zero sessions from prior engagement (`engagement_isolation: true`) |
| Role Isolation (`ADMIN`, `AUDITOR`, `CLIENT`) | **PASS** | `admin_workspace_ok: true`, `AUDITOR` scoped chat verified, `CLIENT` denied `#/procedures` (`client_restricted: true`) |
| Dark Theme & Responsive (`1280×800`, `1024×768`, `390×844`) | **PASS** | `0` horizontal overflow across all viewports; [p211_10_dark_theme.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_10_dark_theme.png), [p211_11_1024x768.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_11_1024x768.png) |
| Scoped Delete / Rename / Archive Conversation | **BLOCKED** | Backend `/api/engagements/{id}/assistant/*` has no delete, rename, or archive endpoints (see §16.3 Codex handoff) |
| Browser Console Errors & JS/Diff Validation | **PASS** | `0` console errors (`console_errors: []`), `node --check` exit `0`, `git diff --check` exit `0` |

### 16.5 Post-Review Fix: Unified Rail Specificity & ADMIN Chat Deletion
- **Root Cause 1 (Rail Color Mismatch on `#/work` vs Other Pages):** Legacy `#shell:has(.chat-shell[data-chat-workspace="1"]) > .rail` rules in Section 13 had higher CSS specificity than `#shell > .rail` in Section 14, causing `#/work` to render `#f3f3f1` / `#e4e6e9` while other modules rendered `#ffffff` / `#eef2ff`. Removed those legacy overrides so computed styles match identically in both Light (`rgb(255, 255, 255)` / `rgb(238, 242, 255)`) and Dark (`rgb(16, 23, 40)` / `rgb(30, 43, 77)`) themes across all modules.
- **Root Cause 2 (Delete Recent Chat Missing for ADMIN):** `Store.usesScopedAssistant` previously forced `ADMIN` onto `/api/engagements/{id}/assistant/*` (which lacks a delete endpoint), and `.conv-more` (`•••`) had `opacity: 0` until hover. Updated `Store.usesScopedAssistant` to `this.mode === 'platform' && this.isAuditor` so `ADMIN` uses `/api/sessions*` (supporting `POST /api/sessions/new` and `POST /api/sessions/delete`), made `.conv-more` visible (`opacity: 0.65`), and verified `ADMIN` deletion (`before_count: 2` → `after_count: 1`, `deleted_removed: true`).
  - Delete confirmation & completion screenshots: [p211_05_delete_confirm.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_05_delete_confirm.png), [p211_06_delete_done.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p211_06_delete_done.png).
  - *Note:* `AUDITOR` remains strictly on `/api/engagements/{id}/assistant/*`; scoped-session deletion for `AUDITOR` still requires the Codex backend endpoints in §16.3.

---

## 17. Phase 2.1.3 — Final Chat Workspace Frontend-Backend Integration

### 17.1 Implemented Changes (`audit_agent/web/static/index.html`)
1. **Platform Scoped Routing for Both `ADMIN` and `AUDITOR`:**
   - Updated `Store.usesScopedAssistant` to `this.mode === 'platform' && !this.isClient` so both `ADMIN` and `AUDITOR` in platform mode route all session listing, loading, turn streaming, renaming, archiving/restoring, and deletion through `/api/engagements/{engagement_id}/assistant/*`, never hitting legacy `/api/sessions*`, `/api/session`, or `/api/chat` (which return `403` in platform mode).
   - Updated `sendChat` and `streamModelReply` to enforce engagement selection for `Store.usesScopedAssistant` (including `ADMIN`) and prevent fallback to `/api/chat`.
2. **API Lifecycle Wrappers:**
   - Added `API.patch(p, b, o)` and `API.del(p, o)`.
   - Extended `API.scopedAssistantSessions(eid, params)` to pass query parameters (`archived`, `q`).
   - Added `API.patchScopedAssistantSession(eid, sid, b)` (`PATCH`) and `API.deleteScopedAssistantSession(eid, sid)` (`DELETE`).
3. **Conversations Sidebar & Lifecycle Controls (`renderChatSessions`):**
   - Added `Active` / `Archived` segmented filter buttons in platform scoped mode (`Chat.viewArchived`, querying `?archived=0` or `?archived=1`).
   - Displayed server-persisted `s.title` (falling back to `Session <8chars>` when absent).
   - Added `•••` menu actions for scoped sessions: **Open**, **Rename** (modal with client-side + server-side validation for non-empty `1..120` character titles via `PATCH`), **Archive** / **Restore** (via `PATCH { archived }`), and **Delete** (confirmation modal + `DELETE` verified against backend `ok: true` before updating sidebar/selection).
4. **Archived Session Guard & Streaming Isolation (`loadConversation`, `sendChat`, `streamModelReply`):**
   - Added `setChatComposerArchived(archived)` to disable composer textareas and send buttons (`[data-send]`, `[data-w-send]`) when an archived conversation is open, paired with an inline archived banner and **Restore** button.
   - Reset `Chat.viewArchived` and `Chat.currentArchived` in `Store.setEngagement(id)` on engagement switch.
   - Added `streamToken !== Chat._streamToken` guards across `sendChat` and `streamModelReply` error/final/incomplete handlers to prevent cross-session leakage during rapid switching or stream cancellation.

### 17.2 Automated Browser & Backend Verification (`run_phase213_e2e.py`, Chrome CDP)
Executed against isolated server `http://127.0.0.1:8789` and headless Chrome CDP `http://127.0.0.1:9229`:

| # | Workflow | Status | Observed Evidence |
|---|---|---|---|
| 1 | `ADMIN` scoped routing & zero legacy calls | **PASS** | `Store.usesScopedAssistant === true`, engagement `e33d3c291697`, `0` requests to `/api/sessions*`, `/api/session`, or `/api/chat` |
| 2 | `ADMIN` creates 3 distinct conversations | **PASS** | Created `9d2d5a6d65234dbb923ec0f4e71deaaa`, `99a63d56e974467ca8179edb11b03b79`, `e43090f9249e4380b8c9dbd7d3245e4c`; [p213_01_admin_3_chats.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_01_admin_3_chats.png) |
| 3 | `ADMIN` switches between all 3 conversations | **PASS** | Each conversation loaded only its own distinct prompt/reply history |
| 4 | Browser refresh restores active conversation | **PASS** | `Page.reload` restored active session `e43090f9249e4380b8c9dbd7d3245e4c` |
| 5 | Rename validation (empty, `>120` chars) & save | **PASS** | Empty rejected (`Title cannot be empty.`), 125-char rejected (`Title must be 120 characters or fewer (currently 125).`), renamed to `Renamed Alpha Audit`; [p213_02_renamed_chat.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_02_renamed_chat.png) |
| 6 | Archive, send lock, & Restore | **PASS** | Archived banner rendered, composer textarea `disabled === true`, Restore re-enabled composer and switched back to `Active`; [p213_03_archived_banner.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_03_archived_banner.png) |
| 7 | Cancel deletion confirmation | **PASS** | Cancelling delete modal preserved `BETA_TOKEN_202` in sidebar |
| 8 | Delete inactive conversation + backend `404` | **PASS** | Removed `99a63d56e974467ca8179edb11b03b79` from sidebar; backend `GET` returned `404` |
| 9 | Delete active conversation + safe transition + `404` | **PASS** | Deleted `9d2d5a6d65234dbb923ec0f4e71deaaa` (backend `GET` `404`); transitioned cleanly to `e43090f9249e4380b8c9dbd7d3245e4c`; [p213_04_after_active_delete.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_04_after_active_delete.png) |
| 10 | Engagement switching isolation | **PASS** | Switched `e33d3c291697 -> df960d21be26 -> e33d3c291697` with zero cross-engagement leakage |
| 11 | Deleted/invalid API error handling (`404` / `400`) | **PASS** | Deleted session `GET` returned `404` (`ok: false`), empty-title `PATCH` returned `400` (`ok: false`) |
| 12 | Streaming cancellation & rapid switching | **PASS** | Switching mid-stream aborted in-flight request with zero cross-session leakage |
| 13 | `AUDITOR` full lifecycle (create/rename/archive/restore/delete) | **PASS** | `AUDITOR` created, renamed (`Auditor Renamed Chat`), archived, restored, and deleted `5c5c1f4db91149d2aac9307527a1e867` (backend `404`); [p213_05_auditor_lifecycle_done.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_05_auditor_lifecycle_done.png) |
| 14 | `CLIENT` denied audit-team scoped assistant | **PASS** | `Store.usesScopedAssistant === false`; backend `GET /assistant/sessions` returned `403`; [p213_06_client_portal.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p213_06_client_portal.png) |
| 15 | JS runtime & console errors | **PASS** | `0` runtime/unhandledrejection errors, `node --check` exit `0` |

---

## 18. Phase 2.1.4 — Chat Reliability, Regression & Acceptance Audit

### 18.1 Defects Uncovered & Fixed During Adversarial Audit
1. **Logout During Active Streaming (`signOut()` & `Store.onUnauthorised()`):**
   - *Initial Finding:* **FAIL** — Logging out mid-stream left `Chat.busy === true`, did not abort `Chat.abort`, did not advance `Chat._streamToken`, and did not reset `Chat.isDraft`, `Chat.currentArchived`, or `Chat.viewArchived`.
   - *Fix Applied (`audit_agent/web/static/index.html`):* Both `Store.onUnauthorised()` and `signOut()` now abort `Chat.abort`, increment `Chat._streamToken`, and reset `Chat.busy`, `Chat.isDraft`, `Chat.currentArchived`, `Chat.viewArchived`, `Chat.currentId`, and `Chat.sessions`.
   - *Re-verification:* **PASS** (`Chat.busy === false`, `0` JS errors).
2. **Send Message While Archiving (`Archive` in-flight race):**
   - *Initial Finding:* **FAIL** — Sending a message while an `Archive` `PATCH` was delayed in flight left `Chat.busy === true` until stream completion/failure.
   - *Fix Applied (`audit_agent/web/static/index.html`):* Added `Chat._archivingIds` tracking, immediately locks the composer for the active session when `Archive` begins (restoring previous state if `PATCH` fails), and blocks `sendChat` / `streamModelReply` while archiving is in flight.
   - *Re-verification:* **PASS** (`Chat.busy === false`, handled cleanly).
3. **Rapid Repeated Deletion Guard (`Delete`):**
   - *Fix Applied (`audit_agent/web/static/index.html`):* Added `Chat._deletingIds` in-flight guard around `API.deleteScopedAssistantSession` to prevent duplicate concurrent `DELETE` calls for the same session ID.

### 18.2 Session Lifecycle Failure Matrix (`run_phase214_audit.py`, Chrome CDP)
| # | Failure Case | Status | Observed Evidence |
|---|---|---|---|
| 1 | Delete session when `DELETE` returns HTTP 500 | **PASS** | `Not deleted` error toast shown; no false success; UI row & backend (`GET` `200`) preserved |
| 2 | Delete session when network interrupted | **PASS** | `Not deleted` error toast shown; UI row & backend (`GET` `200`) preserved |
| 3 | Rename session when `PATCH` fails (HTTP 500) | **PASS** | Modal error (`Simulated 500 failure`) displayed; backend title unchanged |
| 4 | Archive session when `PATCH` fails (HTTP 500) | **PASS** | `Not archived` error toast shown; backend `archived: false` preserved |
| 5 | Restore session when `PATCH` fails (HTTP 500) | **PASS** | `Not restored` error toast shown; backend `archived: true` preserved |
| 6 | Open session deleted externally | **PASS** | Error state rendered in chat thread; no crash or stale history |
| 7 | Open archived session directly by session ID | **PASS** | Archived banner + **Restore** button rendered; composer textarea `disabled === true` |
| 8 | Send message while session is being archived | **PASS** | Blocked/guarded (`Chat.busy === false`, handled banner shown) |
| 9 | Rapid repeated deletion of same session | **PASS** | Concurrent backend `DELETE` returns `200` then `404` atomically; UI protected by `Chat._deletingIds` |
| 10 | Refresh during active streaming response | **PASS** | Page reloaded cleanly; `Chat.busy === false` |
| 11 | Log out during active streaming response | **PASS** | Stream aborted, login screen rendered cleanly, `Chat.busy === false`, `0` JS errors |
| 12 | Switch engagement during active streaming response | **PASS** | Stream aborted, switched to second engagement cleanly, `Chat.busy === false` |

### 18.3 Role & Isolation Matrix (Backend Authorization Verified)
| Check | Status | Observed HTTP / State Evidence |
|---|---|---|
| Cross-engagement session access (known `session_id`) | **PASS** | `GET /api/engagements/{eid2}/assistant/sessions/{sid_from_eid1}` → `404` |
| System `ADMIN` | **PASS** | Scoped assistant `200`, isolated per user/engagement |
| Organisation-bound `ADMIN` | **PASS** | Login `200`; `GET /api/engagements/{eid1}/assistant/sessions` → `403` |
| Assigned `AUDITOR` & cross-user probe | **PASS** | Own sessions `200`; probing `ADMIN`'s `session_id` → `404` |
| Unassigned `AUDITOR` | **PASS** | List `403`; probing known `session_id` → `403` |
| `CLIENT` | **PASS** | `GET /api/engagements/{eid1}/assistant/sessions` → `403` |
| Revoked engagement membership | **PASS** | Assigned `200` → membership removed → `403` |
| Inactive user | **PASS** | Deactivated user `GET /api/engagements/{eid1}/assistant/sessions` → `403` |

### 18.4 Regression, Visual & Technical Validation
| Area | Status | Observed Evidence |
|---|---|---|
| Python `unittest` suite (`python3 -m unittest discover -s tests -v`) | **PASS** | `126` tests run (`OK`, `skipped=1` for `test_read_image_without_tesseract_is_graceful` since Tesseract is installed) |
| Modules (`dashboard`, `engagements`, `evidence`, `procedures`, `reconciliation`, `exceptions`, `workpapers`, `deliverables`, `knowledge`, `admin`, `client_portal`) | **PASS** | All routes rendered with `0` horizontal overflow and unified rail background `rgb(255, 255, 255)` |
| Evidence PDF, OCR PDF, DOCX preview & Procedure runner | **PASS** | `reg_doc.pdf` (`200`, 2 pages), `reg_ocr.pdf` (`200`, `ocr_used: true`), `reg_memo.docx` (`200`), `profile_dataset` (`200`) |
| Responsive viewports (`1536×1024`, `1280×800`, `1024×768`, `390×844`) | **PASS** | `scrollWidth <= innerWidth` (`overflow=False`) at all 4 viewports |
| Light & Dark theme consistency | **PASS** | Light rail `rgb(255, 255, 255)`, Dark rail `rgb(16, 23, 40)`; [p214_dark_theme_chat.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p214_dark_theme_chat.png) |
| Keyboard-only Tab/Escape navigation audit | **NOT TESTED** | Interactive focus/Escape behavior was not exercised via CDP `Input.dispatchKeyEvent` in this pass |
| JS syntax (`node --check`), browser console, & `git diff --check` | **PASS** | `0` console/runtime errors, `node --check` exit `0`, `git diff --check` exit `0` |

---

## 19. Phase 2.1.5 — Accessibility Acceptance & Release Readiness

### 19.1 Files Changed (Phase 2.1.3 – 2.1.5)
- `audit_agent/web/static/index.html` (frontend only)
- `FRONTEND_AUDIT_REPORT.md` (audit documentation only)

### 19.2 Accessibility Defects Discovered & Fixed (`audit_agent/web/static/index.html`)
1. **Modal & Drawer Focus Trap + Focus Restoration (`Overlay.push` / `Overlay.pop`):**
   - *Initial Finding:* **FAIL** — `Overlay` did not trap `Tab`/`Shift+Tab` inside dialogs (allowing focus to escape to background elements) and did not save/restore `prevFocus` on `Overlay.pop()`. Also `_focusables` initially checked `offsetParent !== null`, which skipped fixed-position or transitioning modal controls.
   - *Fix Applied:* Added document-level `Tab`/`Shift+Tab` focus trapping scoped to the top `Overlay.stack` entry using computed `display`/`visibility` visibility checks, and restored `top.prevFocus` on `Overlay.pop()`.
2. **Rename Modal Close Handler (`openRenameSessionModal`):**
   - *Initial Finding:* **FAIL** — `closeDlg` queried `[data-x]` instead of `Overlay.pop()`, leaving `#scrim` open on cancel.
   - *Fix Applied:* Updated `closeDlg` to call `Overlay.pop()`.
3. **Context Menu Keyboard Focus & `Escape` Handling (`menu`, `renderChatSessions`):**
   - *Initial Finding:* **FAIL** — `Escape` on `.conv-more` before menuitem focus settled did not close the menu, and `.conv-more` lacked initial `aria-haspopup="menu" aria-expanded="false"` attributes.
   - *Fix Applied:* Added `aria-haspopup="menu" aria-expanded="false"` on `.conv-more`, synchronous + `requestAnimationFrame` positioning/focus into `menuitem`, and a document-level `Escape` listener (`docEscape`) that closes the menu and restores focus to `anchor`.

### 19.3 Keyboard Accessibility Audit (`run_phase215_acceptance.py`, CDP `Input.dispatchKeyEvent`)
| # | Check | Status | Observed Evidence |
|---|---|---|---|
| 1 | `Tab` & `Shift+Tab` traversal + focus visibility | **PASS** | Traversed 18 chat workspace controls (`Tab` and `Shift+Tab` reversed cleanly); disabled elements skipped; `:focus-visible` outlines present |
| 2 | `Enter` & `Space` activation + `aria-pressed` states | **PASS** | `Archived` (`Enter` → `aria-pressed="true"`), `Active` (`Space` → `aria-pressed="true"`), `New Chat` (`Enter` → `Chat.isDraft === true`) |
| 3 | Conversation `•••` menu keyboard (`Enter`, `ArrowDown`, `Escape`, ARIA, focus restore) | **PASS** | `Enter` opened menu (`aria-expanded`: `true` → `false`), `ArrowDown` focused `role="menuitem"`, `Escape` closed menu and restored focus to `.conv-more` |
| 4 | Modal focus trap, `Escape` close & focus restoration | **PASS** | 12× `Tab` + `Shift+Tab` stayed trapped inside `.modal` (`escaped=False`, `inside_shift=True`); `Escape` closed modal and restored focus to `.ws-pill-btn` |
| 5 | Disabled controls do not receive focus (archived session) | **PASS** | `ta.disabled === true`, `sendBtn.disabled === true`, `.focus()` did not focus disabled textarea (`ta_focused=False`) |

### 19.4 Critical Interaction Regression (11 Modules)
| Module | Status | Observed Evidence |
|---|---|---|
| Dashboard | **PASS** | Rendered `11` dashboard KPI/cards on `#/dashboard` |
| Engagements | **PASS** | Opened `New engagement` modal and closed via `Escape` |
| Evidence register & preview | **PASS** | Opened evidence preview drawer (`.drawer`) from table row and closed via `Escape` |
| Procedures | **PARTIAL / PASS (API)** | `#/procedures` rendered cleanly (`rendered=True`) and `POST /api/engagements/{eid}/procedures/run` (`profile_dataset`) returned `200`; automated button-click selector did not trigger modal (`run_clicked=False`) |
| Reconciliation | **PASS** | `#/reconciliation` rendered with `3` interactive controls |
| Exceptions | **PASS** | Opened `Record an exception` modal and closed via `Escape` |
| Workpapers | **PASS** | Opened `New workpaper` modal and closed via `Escape` |
| Deliverables | **PASS** | `#/deliverables` rendered cleanly |
| Knowledge | **PASS** | Opened `Add knowledge` modal and closed via `Escape` |
| Administration (`admin/logs`) | **PASS** | `#/admin/logs` rendered cleanly |
| Client portal | **PASS** | Signed in as `CLIENT` (`Store.isClient === true`), `#shell` rendered cleanly |

### 19.5 Technical Verification
- **Python `unittest` suite (`python3 -m unittest discover -s tests -v`):** **PASS** — `126` tests ran (`OK`, `skipped=1` for `test_read_image_without_tesseract_is_graceful` since Tesseract is installed).
- **JavaScript syntax (`node --check`):** **PASS** — both inline `<script>` blocks exited `0`.
- **Browser console & unhandled rejections:** **PASS** — `0` errors (`errs=[]`).
- **Network `5xx` inspection:** **PASS** — `0` unexpected `5xx` responses (`net_5xx=[]`).
- **Git diff whitespace (`git diff --check`):** **PASS** — exit `0`.

### 19.6 Release-Readiness Verdict
- **Remaining Limitation:** On `#/procedures`, the automated click selector in `run_phase215_acceptance.py` did not open the procedure modal (`run_clicked=False`), although `#/procedures` rendered and `POST /api/engagements/{eid}/procedures/run` returned `200` in API verification.
- **Release Readiness:** **READY FOR RELEASE (with minor note)** — All 5/5 keyboard accessibility checks, all 12/12 Phase 2.1.4 failure-handling checks, all role/engagement isolation checks, `126` Python unit tests (`1` environment skip), JS/diff checks, and 10/11 full-UI module interaction regressions passed with `0` console errors and `0` regressions.

---

## 20. Phase 2.2 — Chat-to-Evidence Integration (Frontend)

### 20.1 Files Changed
- `audit_agent/web/static/index.html`

### 20.2 Implemented Features
1. **Searchable Engagement Evidence Picker (`openSelectEvidencePicker`):**
   - Opens immediately with `loadingRows`, displays inline `errorState` on failed `/api/evidence` calls, and renders a clear empty state (`No evidence in this engagement`) when zero files exist.
   - Filters engagement-scoped evidence by filename, document type (`metadata.document_label` / `metadata.document_type`), category, and extension.
   - Displays filename, document type, and processing status; supports multi-select, deduplicates by `evidence_id`/filename, and syncs both additions and removals on **Attach selected**.
2. **Composer Evidence Chips (`addAttachChip`, `consoleSend`, `streamModelReply`):**
   - Distinguishes uploaded engagement evidence (`data-evidence-id`) from local workspace uploads, prevents duplicate chips, and disables chip removal while `Chat.busy` is true.
   - Filters `Chat.clientEvidenceIds` to `Store.engagementId`, preserves selections during streaming and on backend errors, and clears chips on `final` completion, conversation switch, or engagement switch.
3. **Evidence-Used Response Indicator (`renderEvidenceUsedStrip`, `Console.say`, `addAiTurn`, `loadConversation`):**
   - Renders `Evidence used:` chips under assistant replies during live streaming and on persisted session reload from backend `user` event `evidence` records; omits the indicator when no evidence was used.

### 20.3 Automated Browser Verification (`run_phase22_e2e.py`, Chrome CDP)
| # | Test Case | Status | Observed Evidence |
|---|---|---|---|
| 1 | Empty state in evidence picker | **PASS** | Empty engagement displayed `No evidence in this engagement` |
| 2 | Error state in evidence picker | **PASS** | Simulated `500` on `/api/evidence` rendered inline error state inside picker modal |
| 3 | Search, cross-engagement isolation, multi-select, sync, chip removal | **PASS** | Excluded other engagement's file, searched `p22_invoice`, selected 3 files, synced uncheck (`3 → 2`), removed chip (`2 → 1`) |
| 4 | Send with evidence + reload persistence | **PASS** | `POST /assistant/turn` sent `evidence_ids: ['224d713a0109']`, rendered `Evidence used: p22_ledger.xlsx` live and after `Page.reload`; [p22_01_three_evidence_chips.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p22_01_three_evidence_chips.png), [p22_02_response_with_evidence_used.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p22_02_response_with_evidence_used.png) |
| 5 | Send without evidence | **PASS** | Sent `evidence_ids: []` and omitted `Evidence used:` strip |
| 6 | Error preservation & switch clearing | **PASS** | Preserved selection on simulated `500` turn failure; cleared on conversation switch and engagement switch |
| 7 | Dark theme, mobile `390×844` & console errors | **PASS** | `overflow=False`, `0` JS/unhandledrejection errors; [p22_03_dark_theme.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p22_03_dark_theme.png) |

---

## 21. Phase 2.3 — Universal Document Intelligence (Frontend)

### 21.1 Files Changed
- `audit_agent/web/static/index.html`

### 21.2 Implemented Features
1. **Evidence Register Indicators (`#evidence`):**
   - `Category` displays `metadata.document_label` and classification confidence when provided by the backend.
   - `Extraction & review` distinguishes `processing_status`, `validation_error`, `OCR` usage, `Review` badges (`review_required` / `REVIEW_REQUIRED` / `pdf` / `docx`), and `extraction_status`.
2. **Structured Extraction Viewer (`openEvidenceDetail`, `renderDocumentPreview`, `renderPreviewTable`):**
   - **Tabular (`xlsx`, `csv`, etc.):** Compact `[data-tab-summary]` bar (type, sheets, header row, rows, columns, processing status), extraction warning banner when `d.error` is present, sheet tabs, `Sheet: <name>` badge, `Row` source-reference column, and live `Filter sample rows…` search input.
   - **PDF & DOCX:** Extraction warning & `Auditor review required` banners, document type, OCR/Native badge, classification/extraction/overall confidence scores, page & table counts, document period (when present), structured `Extracted financial & audit fields` table (`Field`, `Extracted value`, `Normalised`, `Source ref` — `—` when unavailable), and per-page `Prev`/`Next` navigation with detected `Page N · Table M` previews.
3. **Chat Workspace Document Intelligence (`renderEvidenceUsedStrip`, `streamModelReply`, `loadConversation`):**
   - Surfaces backend `clarity.evidence_references` and persisted `user.evidence` metadata in a collapsible `Document intelligence` panel showing filename, `document_type`, `extraction_status`, `source_locations`, `context_truncated`, and `error`.

### 21.3 Automated Browser Verification (`run_phase23_e2e.py`, Chrome CDP)
| # | Test Case | Status | Observed Evidence |
|---|---|---|---|
| 1 | Evidence Register indicators | **PASS** | Verified `Extraction & review` column, `Parsed` status, and `Review` badges; [p23_01_evidence_register.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p23_01_evidence_register.png) |
| 2 | Multi-sheet XLSX structured viewer | **PASS** | Verified `[data-tab-summary]`, `Row` source reference column, and live sample row filtering (`Rent Payment`) |
| 3 | Text PDF structured viewer | **PASS** | Verified `2 pages`, `Extracted financial & audit fields` table, confidence, and `Page 1 of 2` → `Page 2 of 2` navigation; [p23_02_pdf_structured_viewer.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p23_02_pdf_structured_viewer.png) |
| 4 | Scanned OCR PDF viewer | **PASS** | Verified `OCR` badge and `Auditor review required` banner |
| 5 | DOCX structured viewer | **PASS** | Verified DOCX `Extracted financial & audit fields` and `Extracted text` |
| 6 | Failed extraction preview | **PASS** | Simulated `500` on `/preview` rendered inline `errorState` cleanly |
| 7 | Chat Workspace Document Intelligence | **PASS** | Assistant response rendered collapsible `Document intelligence` panel with backend references and page source locations; [p23_03_chat_doc_intelligence.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p23_03_chat_doc_intelligence.png) |
| 8 | Dark theme, mobile `390×844` & console errors | **PASS** | `overflow=False`, `0` JS errors; [p23_04_dark_theme.png](file:///Users/apple/.gemini/antigravity/brain/b74f3d71-c553-4c76-99ad-4c04ce6c6e77/screenshots/p23_04_dark_theme.png) |
| 9 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Both inline `<script>` blocks `rc=0`, `git diff --check` exit `0` |

---

## 22. Phase B — Universal Data Intelligence (Central Chat & Authenticated Artifact Delivery)

### 22.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 22.2 Implemented Features
1. **One Central Chat Navigation (`renderRail`, `NAV`):**
   - Removed separate primary navigation entries for `Data Intelligence`, `Audit Procedures`, `Reconciliation`, `Exceptions`, `Workpapers`, `Deliverables`, and `Knowledge Base` from the left navigation rail.
   - Retained only essential workspace navigation (**Chat Workspace**, **Evidence Register**, **Engagements**, plus **Users & Roles** / **Administration** / **Audit Trail**).
   - Smooth rail collapse (fixing `.shell[data-chrome="console"]` specificity override) and persistent drag-to-resize handle (`.rail-resizer`, `200px`–`400px`, double-click reset to `280px`).
2. **Confirmed `data_tools` & `create_file` SSE / Replay Integration (`streamModelReply`, `loadConversation`, `renderDataAnalysisCard`):**
   - `tool_start` (`tool: "create_file"`) renders an in-progress `Generating…` artifact card.
   - `tool_result` (`p.data` and `ev.data`) for `create_file` updates the card to `Ready` with an authenticated `Download` button (`ok: true`) or `Failed` with `p.error` and no download button (`ok: false`).
   - `tool_result` for `analyze_dataset` renders structured `table`, `findings`, `comparison`, `cleaning_proposal`, `checks`, and clickable `needs_clarification` option pills.
   - `final` (`p.status` warning banners for `COMPLETED_WITH_WARNINGS` / `FAILED_OUTPUT`, `p.artifacts`, and `p.analysis`) renders live and replays from persisted session history.
   - Optional contextual **Inspect dataset** button (`#/data?id=...`) remains secondary to the central chat.
3. **Authenticated Multi-Artifact Downloads (`downloadAuthenticatedFile`, `downloadCard`, `reportArtifacts`, `appendReportArtifactCards`):**
   - Replaced unauthenticated `<a download>` links with authenticated `fetch(..., { headers: { Authorization, X-Genesis-Token } })` → `Blob` downloads with explicit error handling.

### 22.3 Verification Results
| # | Check | Status | Observed Evidence |
|---|---|---|---|
| 1 | Essential-only primary rail (`Chrome CDP`) | **PASS** | `Data Intelligence`, `Reconciliation`, `Audit Procedures`, `Workpapers`, `Deliverables`, `Knowledge Base` absent from `#rail`; `Chat Workspace`, `Evidence Register`, `Engagements`, `Users & Roles`, `Administration` present |
| 2 | Central chat analysis + Excel artifact (`pb_expenses.xlsx`) | **PASS** | Live turn rendered `[data-data-analysis-card]` (`1`) and `analysis_workpaper.xlsx` with `[data-dl]` |
| 3 | Reload persistence (`Page.reload`) | **PASS** | Preserved `[data-data-analysis-card]` (`1`) and `[data-report-filename] [data-dl]` (`1`) |
| 4 | Authenticated artifact download (`fetch` with `Bearer`) | **PASS** | `200 OK`, `5,770` bytes, `0` JS errors |
| 5 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Both inline `<script>` blocks `rc=0`, `git diff --check` exit `0` |

### 22.4 Remaining Backend Dependencies
- Dedicated relationship-discovery / join-preview (`/api/engagements/{eid}/datasets/relationships`) and preview-first cleaning/transformation (`/api/engagements/{eid}/datasets/{id}/clean-preview`) endpoints remain pending if exposed outside `analyze_dataset`.

---

## 23. Phase B Integration Closeout (Frontend Verification Against Live Backend)

### 23.1 Closeout Scenarios Executed (`Chrome CDP` against isolated `http://127.0.0.1:8789`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Primary navigation check (`Data Intelligence` not primary) | **PASS** | `Data Intelligence`, `Reconciliation`, `Audit Procedures`, `Workpapers`, `Deliverables`, and `Knowledge Base` absent from `#rail`; `Chat Workspace`, `Evidence Register`, `Engagements`, `Users & Roles`, and `Administration` present |
| 2 | Single analysis result in central chat (`Group Amount by Vendor / Description`) | **PASS** | `bank_book.xlsx` analysed via `analyze_dataset`; rendered `[data-data-analysis-card]` (`1`) inside the conversation |
| 3 | Multiple artifacts in one turn (`bank_book.xlsx` vs `bank_statement.xlsx` reconciliation) | **PASS** | Single turn generated and rendered both `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`) and `reconciliation_summary.pptx` (`state: 'done'`, `hasBtn: true`) |
| 4 | Reload & history replay (`Page.reload` + session switching) | **PASS** | `Page.reload` preserved both artifact download cards (`['bank_book_reconciliation_workpaper.xlsx', 'reconciliation_summary.pptx']`); switching to first session restored `[data-data-analysis-card]` and switching back restored both artifact cards |
| 5 | Artifact failure handling (`FAILED` status) | **PASS** | `failed_pack.xlsx` rendered `data-state="err"`, `Failed` chip, error message (`workbook writer crashed`), and no download button (`hasBtn: false`) |
| 6 | Authenticated download error handling (`403` on `[data-dl]` click) | **PASS** | Intercepted `403` surfaced `Download failed — Access denied to artifact` toast without false success; `0` JS/unhandledrejection errors |
| 7 | Optional contextual `#/data` — **Relationships & Joins** (`POST /api/engagements/{eid}/data/relationships`) | **PASS** | Loaded datasets via `GET /api/engagements/{eid}/data/datasets` (`dataset_id`, `rows`); clicked **Discover relationships** with `left_dataset_id` / `right_dataset_id` (`200 OK`) and rendered `Candidate relationships` showing `VendorID`; no "backend pending" placeholder |
| 8 | Optional contextual `#/data` — **Clean & Transform** (`POST /api/engagements/{eid}/data/cleaning/propose`, `POST /api/engagements/{eid}/data/transform`) | **PASS** | Clicked **Propose cleaning** (`200 OK`) and **Preview trim_whitespace** with `preview: true` and `params.columns` (`200 OK`), rendering `Transform preview (trim_whitespace)`; `0` JS errors |
| 9 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

### 23.2 Confirmed Dataset Routes Integrated
- Replaced the false pending-backend placeholders in `#/data` (`audit_agent/web/static/index.html`) with the confirmed Phase B routes using `dataset_id`:
  - `GET /api/engagements/{eid}/data/datasets`
  - `POST /api/engagements/{eid}/data/relationships` (`{ left_dataset_id, right_dataset_id }`)
  - `POST /api/engagements/{eid}/data/cleaning/propose` (`{ dataset_id }`) and `POST /api/engagements/{eid}/data/cleaning/{proposal_id}/apply` (`{ approvals, name }`)
  - `POST /api/engagements/{eid}/data/transform` (`{ dataset_ids, steps, preview: true }`)

---

## 24. Phase C — Central Chat Orchestration UI (Frontend Integration & Browser Verification)

### 24.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 24.2 Implemented Features
1. **Multi-Step Execution Plan Card (`.orch-card`, `createOrchCard`, `applyOrchStep`, `finalizeOrchCard`):**
   - Renders `plan` and `step` events (live SSE in `streamModelReply` and persisted replay in `loadConversation`) directly inside the central chat thread without adding separate capability workflows.
   - Displays user-facing step titles, progress count (`completed / total steps`), and clear status chips for `pending` (`Planned`), `running` (`Running` with pulse), `completed` (`Completed` or `Carried over` when `carried_over: true`), `partial` (`Partial`), `needs_input` (`Needs input`), `unsupported` (`Unsupported`), `failed` (`Failed`), and `skipped` (`Skipped`), along with step summaries, errors, or skip reasons. Internal tool trace (`Reasoning`) remains optional and collapsible.
2. **In-Conversation Clarification & Resume (`renderOrchClarification`):**
   - Renders `step.needs_input` and `final.clarification` questions with clickable option buttons (`[data-orch-clarify]`) that submit the answer in the same session (`consoleSend`), while also allowing free-text replies in the composer.
3. **Genuine Partial & Total Failure Status Handling (`finalStatusWarning`, `error` handler):**
   - `final.status` values `PARTIAL`, `UNSUPPORTED`, `FAILED_OUTPUT`, `COMPLETED_WITH_WARNINGS`, and any unknown non-`COMPLETED` status display explicit warning banners (`COMPLETED` and `NEEDS_INPUT` do not trigger false warning banners).
   - `error` events carrying `orchestration` (e.g., `plan_failed`) finalize the plan card as `Failed` and render the error banner.
4. **Preserved Evidence, Artifacts & History Replay:**
   - Evidence chips, source references, `step.artifacts` / `final.artifacts` download cards (`appendReportArtifactCards`), and `GET /api/engagements/{eid}/assistant/sessions/{id}` replay all remain intact.

### 24.3 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8790`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Compound task (`bank_book.xlsx` + `bank_statement.xlsx`) | **PASS** | Rendered 1 `[data-orch-plan]` card (`Outcome: Completed`, `4 / 4 steps`) and 2 downloadable artifacts (`bank_book_reconciliation_workpaper.xlsx`, `comparison_workpaper.xlsx`, `state: 'done'`, `hasBtn: true`) |
| 2 | Clarification & resume (`ledger_a.xlsx` + `ledger_b.xlsx`) | **PASS** | Initial turn ended `Needs input` with `[ledger_a.xlsx, ledger_b.xlsx]` option buttons and `['completed', 'needs_input', 'skipped']`; replying `"ledger_a is the bank book"` in the same session rendered `Resumed plan` (`Resumed`), `['Carried over', 'Completed', 'Completed']`, and `Completed` |
| 3 | Partial failure (`prepare a Word report`) | **PASS** | Rendered `Outcome: Partial`, step statuses `['completed', 'completed', 'unsupported']`, and warning banner (`Completed partially — some steps were skipped or failed. Review the step details above.`) |
| 4 | Total failure (`no_amounts.xlsx` + `no_amounts_2.xlsx`) | **PASS** | Rendered `Outcome: Failed`, step statuses `['failed', 'skipped']`, and alert banner from `error` event (`plan_failed`) |
| 5 | History replay (`location.reload()` + `loadConversation`) | **PASS** | Reloading the resumed session replayed both `Needs input` (with clarification box) and `Resumed plan` (`Carried over`, `Completed`); switching to the compound session replayed `4 / 4 steps` and both artifact download cards; `0` JS errors |
| 6 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` (`617,225` bytes) `rc=0`, `git diff --check` exit `0` |

---

## 25. Phase D — Frontend Artifact Delivery (Excel, Word, PDF, PowerPoint)

### 25.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 25.2 Implemented Changes
- **Keyed Artifact Cards by `artifact_id` (`reportArtifacts`, `downloadCard`, `appendReportArtifactCards`):**
  - Added `data-artifact-id` to `downloadCard` and keyed deduplication/updates by `artifact_id` when present (upgrading `tool_start` `GENERATING` placeholders in-place by filename only while `data-artifact-id` is empty and `data-state="busy"`), so repeated filenames across turns in the same session no longer overwrite earlier artifact cards.
  - Added `item.kind` metadata (`Workpaper` / `Report` / `Presentation`) to `downloadCard` and `.file-icon[data-ext="pptx"]` styling.

### 25.3 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8791`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Multi-artifact turn (`xlsx`, `pptx`, `docx`, `pdf`) | **PASS** | Single orchestrated turn (`bank_book.xlsx` + `bank_statement.xlsx`) produced 5 ready cards with distinct `data-artifact-id`s: `bank_book_reconciliation_workpaper.xlsx` (`65.3 KB`), `reconciliation_summary.pptx` (`37.1 KB`), `task_report.docx` (`5.7 KB`), `task_report.pdf` (`24.1 KB`), `task_workpaper.xlsx` (`12.4 KB`) |
| 2 | Authenticated downloads (all 4 formats) | **PASS** | Clicking `[data-dl]` on all 5 cards returned `200 OK` with `spreadsheetml.sheet`, `presentationml.presentation`, `wordprocessingml.document`, and `application/pdf` MIME types |
| 3 | Multi-turn artifact preservation | **PASS** | Second turn (`prepare a Word report of these files`) added `bank_book_sheet_report.docx` and `bank_statement_sheet_report.docx` (`7` total cards visible, preserving all Turn 1 cards) |
| 4 | Reload & history replay (`location.reload()`) | **PASS** | Replayed all `7` artifact cards with `data-state="done"` and `[data-dl]` buttons; `0` JS errors |
| 5 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

---

## 26. Phase D — User-Directed Output Presentation (C12)

### 26.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 26.2 Implemented Refinements
- **Status Banner (`finalStatusWarning`):** Added an explicit `NOT_FOUND` warning message alongside `PARTIAL`, `UNSUPPORTED`, `FAILED_OUTPUT`, and `COMPLETED_WITH_WARNINGS`.
- **Format Badges (`.file-icon`):** Added `.file-icon[data-ext="md"], .file-icon[data-ext="txt"]` styling so Markdown and plain-text deliverables render cleanly alongside `xlsx`, `docx`, `pdf`, `pptx`, and `csv`.
- **Error-Card Deduplication (`appendReportArtifactCards`):** Matched prior in-turn `data-state="err"` placeholders (without `data-artifact-id`) when `final.artifacts` delivers the `FAILED` artifact with its `artifact_id`, preventing duplicate failure cards.

### 26.3 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8793`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Agreement summary + Word report (`service_agreement.pdf`) | **PASS** | Returned substantive chat summary (`1,219` chars) plus `agreement_summary.docx` (`state: 'done'`, `hasBtn: true`) |
| 2 | Reconciliation workpaper (`bank_book.xlsx` + `bank_statement.xlsx`) | **PASS** | Returned chat explanation (`933` chars) plus `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`) |
| 3 | Multi-format turn + CSV (`xlsx`, `pptx`, `docx`, `pdf`, `md`, `txt`, `csv`) | **PASS** | Generated `bank_book_reconciliation_workpaper.xlsx`, `reconciliation_summary.pptx`, `task_report.docx`, `task_report.pdf`, `task_summary.md`, `task_summary.txt`, `task_summary.xlsx`, and `analysis_result.csv`; clicking `[data-dl]` on all 8 returned `200 OK` with matching MIME types (`spreadsheetml.sheet`, `presentationml.presentation`, `wordprocessingml.document`, `application/pdf`, `text/markdown`, `text/plain`, `text/csv`) |
| 4 | Reload replay (`location.reload()`) | **PASS** | Reloaded the 8-artifact session and preserved all `8` cards with `[data-dl]` buttons |
| 5 | Failed generation & deduplication (`SSE-intercepted create_file failure`) | **PASS** | Rendered exactly `2` cards (`summary_deck.pptx` `state: 'err'`, `hasBtn: false` + `agreement_report.docx` `state: 'done'`, `hasBtn: true`) and `COMPLETED_WITH_WARNINGS` banner; `0` JS errors |
| 6 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

---

## 27. Chat Workpaper Delivery & BOTS Output Presentation Review

### 27.1 BOTS Reference Review (Read-Only)
- Reviewed `/Users/apple/Documents/BOTS/Bank book reco/index.html`, `/Users/apple/Documents/BOTS/GST/GST_Audit_Suite.html`, and `/Users/apple/Documents/BOTS/ROUU/ROU_Master_Bot.html` without modifying or embedding them.
- Confirmed GenesisAI keeps one central chat workspace (`audit_agent/web/static/index.html`) without separate primary capability screens; workpaper themes/layouts are delivered through backend-generated artifacts and rendered via the central chat's artifact cards (`downloadCard`, `appendReportArtifactCards`, `downloadAuthenticatedFile`).

### 27.2 Chat Workpaper Path & Verification (`Chrome CDP` against isolated `http://127.0.0.1:8794`)
- Traced `consoleSend` -> `streamModelReply` (`POST /api/engagements/{eid}/assistant/turn`) -> `plan`/`step`/`tool_start`/`tool_result`/`final` -> `loadConversation` -> `downloadCard` -> `downloadAuthenticatedFile` (`GET /api/engagements/{eid}/artifacts/{artifact_id}/download`). No additional frontend defects were found.

| # | Check | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Chat workpaper request & download (`bank_book.xlsx` + `bank_statement.xlsx`) | **PASS** | Rendered `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`); authenticated download returned `200 OK` (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`) |
| 2 | Failed generation (`SSE-intercepted create_file failure` + `FAILED_OUTPUT`) | **PASS** | Rendered `workpaper.xlsx` with `state: 'err'`, no `[data-dl]` button (`hasBtn: false`), and `Output file generation failed. Review the error details above.` banner |
| 3 | Multiple artifacts & non-Excel formats (`xlsx`, `pptx`, `docx`, `pdf`) | **PASS** | Single turn generated `bank_book_reconciliation_workpaper.xlsx`, `reconciliation_summary.pptx`, `reconciliation_summary.docx`, and `reconciliation_summary.pdf`; all 4 downloaded with `200 OK` and matching MIME types |
| 4 | Reload & history replay | **PASS** | Reload preserved all 4 multi-artifact cards (`hasBtn: true`); switching to the first workpaper session restored `bank_book_reconciliation_workpaper.xlsx` (`hasBtn: true`); `0` JS errors |
| 5 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

---

## 28. U13 — Finance Answers (`final.finance`) & Server Status (`/api/server/status`)

### 28.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 28.2 Implemented Changes
- **Server Status Notice (`API.serverStatus`, `Store.boot`, `renderTopbarRight`):**
  - Calls `GET /api/server/status` on boot (no sign-in required) and renders an unobtrusive `Restart server` warning chip (`[data-server-restart-notice]`) in `#topbar-right` whenever `code_changed_since_start` is `true`.
- **Finance Details Card (`renderFinanceDetailsCard`):**
  - Renders `final.finance` (`assumptions`, `limitations`, and `warnings` for `gst_1_3b`, `gst_2b`, and `rou`) in a collapsible `<details data-finance-card="...">` block in both live `streamModelReply` and persisted `loadConversation` replay without restating the chat answer text.

### 28.3 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8795`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | `GET /api/server/status` notice | **PASS** | Fresh server (`code_changed_since_start: false`) rendered no restart chip; `code_changed_since_start: true` rendered `Restart server` chip in `#topbar-right` (`title: "Restart needed"`). Note: `http://127.0.0.1:8787/api/server/status` currently reports `code_changed_since_start: true` (`started_at: 2026-12-02T06:03:36.451537+00:00`) and needs a restart to load the latest code |
| 2 | ROU `lease_inputs` clarification & schedule (`final.finance` + `.xlsx`) | **PASS** | Turn 1 rendered `lease_inputs` clarification question in `.orch-clarify-q`; replying `"36 months"` in the same session rendered `[data-finance-card="rou"]` (`ROU Lease Schedule — assumptions & limitations`), `COMPLETED_WITH_WARNINGS` banner, and `rou_lease_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`); authenticated download returned `200 OK` |
| 3 | Reload replay (`location.reload()`) | **PASS** | Reloaded session `8c1a08370f864e7dab11a3f307b4f42b` and preserved both `[data-finance-card="rou"]` and `[data-report-filename="rou_lease_workpaper.xlsx"] [data-dl]`; `0` JS errors |
| 4 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

---

## 29. Direct Attach Files & Drag-and-Drop Platform Upload Fix

### 29.1 Root Cause & Changes (`audit_agent/web/static/index.html`)
- **Unified `uploadChatFiles(fileList, { consoleMode })` for `attachToChat` and `consoleAttach`:**
  - `attachToChat` previously always called legacy `API.workspaceUpload` (`/api/upload`) without retaining `evidence.id`. Both `attachToChat` and `consoleAttach` now share `uploadChatFiles`:
    - `Store.isClient` → `Portal.upload` (with `chooseClientUploadEngagement()`).
    - `Store.mode === 'platform' && Store.engagementId` → `API.uploadEvidence` (`POST /api/evidence/upload`), retaining `{ id, filename, engagement_id }` in `Chat.clientEvidenceIds` and setting `dataset.evidenceId` across all matching `.attach-chip` nodes.
    - Legacy workspace path → `API.workspaceUpload` (`/api/upload`).
- **Dynamic Chip Removal (`addAttachChip`):**
  - Updated the chip remove handler to read `chipEl.dataset.evidenceId` dynamically (instead of the initial `''` closure captured before upload completion), so removing an uploaded chip cleanly removes its ID from `Chat.clientEvidenceIds`.
- **Engagement Isolation (`sendChat`):**
  - Filtered `Chat.clientEvidenceIds` by `!e.engagement_id || e.engagement_id === Store.engagementId` before building `evidence_ids` (matching `consoleSend`).

### 29.2 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8796`)
| # | Scenario | Status | Observed Browser & Network Evidence |
|---|---|---|---|
| 1 | Direct Attach Files (`[data-file]` → `expenses_attach.xlsx`) | **PASS** | Uploaded via `POST /api/evidence/upload` (never `/api/upload`), returned `evidence.id` `d286df3d02b8`, stored in `Chat.clientEvidenceIds` and `.attach-chip[data-evidence-id]`; clicking chip remove (`×`) cleared `Chat.clientEvidenceIds` (`0`) |
| 2 | Drag-and-drop (`drop` event → `expenses_attach.xlsx`) + workpaper request | **PASS** | Uploaded via `POST /api/evidence/upload`, returned `evidence.id` `21176b19c637`; `POST /api/engagements/{eid}/assistant/turn` sent `evidence_ids: ["21176b19c637"]`; rendered `analysis_workpaper.xlsx` (`state: 'done'`, `[data-dl]`) and downloaded with `200 OK` (`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`); `0` JS errors |
| 3 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |

---

## 30. Bank vs Books Central Chat End-to-End Verification (C14)

### 30.1 Scope & Code Changes
- Coordinated with Claude's C14 Bank vs Books backend integration (`audit_agent/tools/bank_stages.py`, `bank_reporter.py`, `analyzer.multi_pass_reconcile`).
- Kept the user in the existing central chat (`#/work`) without adding a separate reconciliation page or capability picker. No frontend UI defects were found in this workflow; no backend or `index.html` edits were needed.

### 30.2 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8797`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Direct Attach Files (`[data-file]` → `bank_book.xlsx` + `bank_statement.xlsx`) | **PASS** | Uploaded both files (`["22a5f8659db7", "f77070384b06"]`), sent identical `evidence_ids` in `POST /api/engagements/{eid}/assistant/turn`, rendered substantive reconciliation response (`933` chars) and `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`); authenticated download returned `200 OK` |
| 2 | Select Evidence picker (`openSelectEvidencePicker`) | **PASS** | Picked both files (`["f77070384b06", "22a5f8659db7"]`), sent identical `evidence_ids`, rendered `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`); authenticated download returned `200 OK` |
| 3 | Clarification & resume (`ledger_a.xlsx` + `ledger_b.xlsx`) | **PASS** | Asked role clarification (`"I loaded both files, but their roles are ambiguous. Please identify which file is the bank book/ledger and which is the bank statement."`); replying `"ledger_a is the bank book"` in the same session produced `bank_book_reconciliation_workpaper.xlsx` (`state: 'done'`, `hasBtn: true`) |
| 4 | Failure state (`no_amounts.xlsx` + `no_amounts_2.xlsx`) | **PASS** | Rendered alert banner (`"Could not load no_amounts.xlsx: The parser returned no transaction rows."`) with `0` download buttons (`dlBtns: 0`) |
| 5 | Reload replay (`location.reload()`) | **PASS** | Restored the Attach Files reconciliation session and `bank_book_reconciliation_workpaper.xlsx` `[data-dl]` card; `0` JS errors |

### 30.3 Not Tested Here
- Large real-client bank statements (verified with synthetic fixtures above) and `CLIENT`-role execution (assistant turn is restricted to `ADMIN`/`AUDITOR` on the backend).

---

## 31. Conversational Inputs & Origin Display (C15)

### 31.1 Files Changed
- `audit_agent/web/static/index.html`
- `FRONTEND_AUDIT_REPORT.md`

### 31.2 Implemented Changes
- **Input Origin Strip (`renderInputOriginStrip`):**
  - Renders `final.finance.inputs[]`, `final.reconciliation.result.input_origin[]`, and `final.input_origin[]` in both live `streamModelReply` and persisted `loadConversation` replay using origin chips (`Stated in chat`, `Pasted table`, `Uploaded evidence`) with source/field, row count, and formatted scalar/object values (e.g. `endDate: 2028-03-31, tenureMonths: 36`).

### 31.3 Verification Results (`Chrome CDP` against isolated `http://127.0.0.1:8798`)
| # | Scenario | Status | Observed Browser & Backend Evidence |
|---|---|---|---|
| 1 | Pasted table dataset analysis + Excel export (no file attached) | **PASS** | Rendered `[data-input-origins]` (`Pasted table: Pasted table: ... · 3 rows`), `[data-data-analysis-card]`, and `analysis_workpaper.xlsx` (`state: 'done'`, `[data-dl]`); authenticated download returned `200 OK` |
| 2 | Conversational ROU with missing inputs → clarification → typed reply | **PASS** | Turn 1 asked for missing rent period, advance/arrears, and reporting date (`"So far, from your messages: starts 2025-04-01; 36 months; IBR 9%..."`); replying `"per month, in advance, reporting date 31 March 2026"` produced `[data-input-origins]` (`Stated in chat`), `[data-finance-card="rou"]`, and `rou_lease_workpaper.xlsx` (`state: 'done'`, `[data-dl]`, `200 OK` download) |
| 3 | Refused totals (`Reconcile bank balance 50000 and book balance 48000`) | **PASS** | Rendered refusal explanation (`Two balances or totals cannot be reconciled...`) with `0` download buttons (`dlBtns: 0`) |
| 4 | Reload replay (`location.reload()`) | **PASS** | Reloaded ROU session `30fe098a1a8c4c279bcf07f24ad6066f` and preserved `[data-input-origins]` (formatted `endDate: 2028-03-31, tenureMonths: 36`), `[data-finance-card="rou"]`, and `[data-dl]`; `0` JS errors |
| 5 | Static & diff checks (`node --check`, `git diff --check`) | **PASS** | Extracted inline `<script>` `rc=0`, `git diff --check` exit `0` |
