# GenesisAI — Consolidated Report

**This is the single working report.** Updates are made here; no separate report files are created.
**Last updated:** 2 December 2026 · **Branch:** `stage1-critical-fixes` (and `main`) · **Last commit:** `4bc0461`; Phase 1A and Phase A work is **uncommitted**; Part 1 describes the earlier state at `e844e6f`
**Sensitive:** contains open security findings. Share with care.

**Evidence tags:** **[T]** verified by executing a test · **[S]** verified by source inspection · **[R]** reported by a previous agent, not re-verified · **[U]** not verified · **[J]** judgement · **[Rec]** recommendation

| Part | Contents |
|---|---|
| 0 | Status, decisions, change log |
| 1 | Current-state assessment (§1–§20) |
| 2 | Data protection and Phase 1A implementation plan |
| 3 | Assistant event contract (C1–C6) |
| 4 | Interface specification for Antigravity (U0–U10) |
| 5 | How to reproduce the checks |

---

## Part 0 — Status, decisions, change log

### Status

| Item | State |
|---|---|
| Assessment | Done; accepted as the working baseline |
| Repository and data protection (R0–R5) | **Done** 1–2 December; see the record below |
| Data already in Git history (R6) | **Open**; do not push this repository |
| Passwords (P1–P6) | Planned; not started |
| Event contract version 1 | **Implemented** in the backend, with amendments (Part 3); fixtures in `tests/fixtures/` |
| Phase 1A backend (changes 1–10) | **Implemented**; gate A1–A9 **not met** (A6 and A9), see below |
| Phase A: document intelligence backend | **Slice 1 implemented**; see the Phase A completion report below |
| Antigravity interface work | `index.html` has uncommitted changes I did not make. **Confirmed by reading the code against the backend (not by running a browser):** the artifact contract (C8) and the data-analysis events (C9) are integrated; the `/data/...` routes, the document API (C7) and `final.answer` / `final.coverage` are **not called or rendered**. See the Phase B integration closeout below. FRONTEND_AUDIT_REPORT.md §22 reports its own browser checks; I did not re-run them. **Updated after §23 (Antigravity, later on 2 Dec):** the dataset routes in the `#/data` view now call the confirmed `/data/...` routes (re-checked by reading the current `index.html`); the document API (C7) and `final.answer` / `final.coverage` are still not called or rendered |
| Phase B: data intelligence and chat file delivery | **Backend implemented, inside the central chat**; see the Phase B completion report below. Smoke-tested, not hardened |
| Phase C: central agent orchestrator (backend) | **Backend implemented and smoke-tested** (compound task, clarification and resume, partial and total failure); contract C10 below is ready for the frontend. Not hardened; frontend not started |
| Phase D: output and workpaper generation (backend) | **Implemented and smoke-tested**: Excel, Word, PDF, PowerPoint, CSV, Markdown and text from task results, now **chosen by the user's own words** for content and presentation (C12); document summaries come from the document engine's verified output. Artifact contract C8 unchanged. Not hardened; frontend not started |
| Chat workpaper delivery defect, and the bank / GST / ROU tools (backend) | **Defect root-caused and fixed; GST and ROU tools integrated; bank tool already present and sped up**; see C13 below. Smoke-tested through the real chat server with synthetic files; 301 tests passed in an isolated copy. **The server that was running was an old process and has to be restarted to get any of this** (`GET /api/server/status` now reports it). Not hardened |
| Bank vs Books: matching stages and workpaper sections from the BOTS tool (backend) | **Implemented and compared with the BOTS bank engine on synthetic data**; see C14. Six stages added on the lines the engine leaves open, two new workbook sheets, row links. 316 tests passed in an isolated copy. Parity with the BOTS tool is **not claimed**; the comparison is specific (C14.3). Not hardened |
| Facts and pasted data given in chat, for every engine (backend) | **Implemented and checked through the real chat endpoint with synthetic data**; see C15. ROU, Bank vs Books, GSTR-1 vs 3B, GSTR-2B vs register and the dataset analysis procedures take typed facts and complete pasted tables, ask for what is missing, keep the origin of each input, refuse totals where rows are needed. 345 tests passed in an isolated copy. Not hardened; no browser check |
| Universal chat orchestration: one capability registry, intent before inputs (backend) | **Root cause found and fixed; checked across the existing capabilities**; see C16. A text request stating a lease was answered "The selected evidence has no table I can read"; capabilities are now chosen from the user's words, then from facts the message states, never from files, modes, preferences or earlier evidence. 365 tests passed in an isolated copy. Not hardened; no browser check |
| Phases E to F | **Not started** |
| Hosted providers (Gemini, Groq, OpenRouter) | Deliberately not integrated |

**Waiting on you:** restarting the server (the running one is an old process; C13.1 cause 1), deciding the default ROU interest basis (C13.3 tradeoffs), passing U13 and U12 (Phase D file types and the card-key correction) and U11 (Phase C, C10 orchestration events) and the remaining parts of Parts 3 and 4 (C7 document API, `final.answer` and `final.coverage` rendering) to Antigravity (I cannot message it), plus the remaining open items listed under "Update after FRONTEND_AUDIT_REPORT.md §23" in the Phase B integration closeout; a decision on committing the uncommitted work; the password work (D6); R6.

### Phase 1A gate A1–A9 (measured 2 Dec; synthetic documents unless stated)

| # | Criterion | Result | Evidence |
|---|---|---|---|
| A1 | All 8 facts reach the model | **PASS** | 8/8 in the first model request for a 1-page and a 9-page agreement, in automatic and document-extraction modes (scripted model) |
| A2 | No request silently exceeds the window | **PASS** | Every request sends `truncate: false`; overflow is refused, retried once smaller, then reported. Real runs evaluated 318, 581 and 2,219 tokens against 4,096 |
| A3 | Three files represented or omissions reported | **PASS** | `test_three_documents_are_each_represented`: two answered, one unreadable and named, none dropped |
| A4 | No empty tool-result display, live or replayed | **PASS (backend)** | The interface's own expression gave 0 empty displays over 15 live and replayed results. Not checked in a browser |
| A5 | At least 30 routing prompts | **PASS** | 43 prompts, each also with 12 preference suffixes: 559 checks, 0 failures (was 21/43) |
| A6 | Important claims have source references | **FAILED** | Met for prose documents (every found item carries a checked quotation and page). **Not met for spreadsheet inspection:** the model's prose is kept (decision D3), and only figures are matched to source cells; non-numeric statements are unchecked |
| A7 | Reconciliation and security tests unchanged | **PASS, with one authorised exception** | Golden reconciliation results identical; engines, reporters, auth, database and extractor files byte-identical; existing tests pass. Only change: two client-name strings in `test_stage1_security.py` anonymised at your request |
| A8 | Real `qwen2.5:3b`, 3 runs, none invented | **PASS** | 9-page agreement: 8/8, 8/8, 8/8, all `COMPLETED`, ~27 s. 1-page agreement: 7/8 in all 3 runs; the eighth was held back as "needs review" because the model quoted the wrong sentence, which is the intended behaviour |
| A9 | 3 unfamiliar non-confidential documents of yours | **NOT DONE** | Needs you |

**Phase 1A is not complete.** Test suite in an isolated copy: **232 run, 231 passed, 1 skipped**; Python compiles; `git diff --check` clean.

### Phase A completion report: slice 1 (document intelligence backend)

**Features implemented**

| Feature | State |
|---|---|
| Multi-file inventory and format detection from content | Done (`format_detection.py`; inventory, upload and extraction report it) |
| Structured extraction, all formats the extractor supports | Reused unchanged; misnamed files are read as what they are |
| Persistent extraction and passage index (SQLite FTS5) | Done (`document_index.py`); reused by the assistant |
| Contract clause and party, date, amount, period candidates | Done (`clause_candidates.py`), added to `field_candidates` as `clause_*`, all marked for review |
| Retrieval by item, page, paragraph, row and free text | Done (`retrieval.py`, search API) |
| Questions about unfamiliar documents | Done: item answers for contracts and invoices, free findings otherwise |
| Source-verified answers, exact quotations, locations | Done for prose documents (`answering.py`) |
| Missing information and partial coverage | Done: `found`, `needs_review`, `not_found`, `not_found_in_reviewed`; coverage per document |
| Cross-document comparison | Done, deterministic (`comparison.py`, compare API) |
| Follow-up questions | Done: earlier question carried forward; "the other one" reuses the previous items |
| Unsupported, corrupt and unreadable files | Done: reported per file, never silently skipped |
| Download of originals with hash check | Done |
| Context budgeting and overflow guard | Done (`context_budget.py`, Ollama `truncate: false`) |

**Existing modules reused:** `document_intelligence.py` (contract v1.0 unchanged), `pdf_reader.py`, `parser.py`, `document_classifier.py` (classification uses text only, not filenames), evidence service and authorisation, `engagement_assistant.py`, `loop.py`, `ollama_client.py`, reconciliation engines.

**New modules:** `agent/events.py`, `task_router.py`, `context_budget.py`, `retrieval.py`, `answering.py`, `document_index.py`, `comparison.py`; `platform/documents.py`; `tools/format_detection.py`, `clause_candidates.py`.

**Changed modules:** `engagement_assistant.py`, `loop.py`, `ollama_client.py`, `web/server.py`, `web/platform_api.py`. Anonymisation edits in `BACKEND_REPORTS.md`, `FRONTEND_AUDIT_REPORT.md`, `tests/test_stage1_security.py`.

**API contracts added or changed:** Part 3 (events) and C7 (document API). Behaviour changes to know: every model request now refuses oversized prompts; the default answer limit is 700 tokens; spreadsheet answers report `PARTIAL` when a file was left out or a figure is unverified; `preview` is always present on tool results; `clarity.plan` and `clarity.capability` are new.

**Frontend integration required:** everything in Part 4, including the C7 screens. I did not edit `index.html`.

**Still incomplete**

- A6 for spreadsheets and A9 (Phase 1A gate).
- Server-side cancellation: closing the stream does not stop a running model call.
- Per-file progress is sent, but a model call cannot be interrupted.
- No upload-time automatic indexing; indexing is on request or at first use.
- Phases B to F.

**Known limitations**

- Item wording lists are English and contract- and invoice-oriented; other languages and unusual wording will be reported as `not_found_in_reviewed` after a sweep, not guessed.
- The tool-using route is weak on a 3B model: in one real run "Process the ledger" ended with a partial, unhelpful answer. Reading and question requests no longer use it.
- Each prose document costs one model call, about 27 s on this machine; 8 documents take about 4 minutes.
- Comparison covers contract and invoice items and table column names; it does not compare cell values (Phase B).
- Genuine `.xlsb` extraction is still unverified. `.pptx` input remains unsupported.
- The index stores extracted text unencrypted in `audit_output/` (FileVault is off).
- Token estimates were fitted to 12 samples and run 5 to 29% high; the Ollama refusal is the real guard and was verified on 0.40.19 only.
- Evidence and upload responses already expose the absolute `stored_path` (existing behaviour).

**Smoke checks performed:** isolated full suite (232 run, 231 passed, 1 skipped); API and event contract fixtures validated by `events.validate_event`; real-model runs on synthetic agreements and a workbook; Python compile; `git diff --check`. **Not done:** browser checks for the three roles (the interface is being changed by someone else), and anything Antigravity may have verified.

**Next phase:** Phase B (data intelligence), starting with dataset profiling and column mapping on the existing parser and cleaner.

### Phase B completion report: data intelligence inside the central chat, and artifact delivery (backend)

**Direction applied (your correction of 2 Dec):** one central chat. Data intelligence is an internal engine the orchestrator calls; there is no data module, navigation item or separate workflow. The routes under `/data/` below only serve optional "open this result" views and follow-up actions. Only the backend was changed; `index.html` was not touched by me.

**Implementation map (what existed, what was reused)**

| Area | Existing | Decision |
|---|---|---|
| File ingestion | `parser.parse_tabular_file`, `_load_xls_workbook`, evidence service, Phase A `format_detection`, `DocumentService._item/_source_path` | Reused for access, paths and format checks. A streaming loader was added because the parser loads every row into memory and assumes finance headers |
| Value parsing | Phase A `_normalise_amount`, `_normalise_date` (refuse to guess ambiguous dates) | Reused in `data/values.py` |
| Profiling and duplicates | `analyzer.profile_dataset`, `detect_duplicates` (list-of-dicts, no row locations, no quality score) | New streaming `data/profile.py`; the old tools are untouched and still serve the original chat routes |
| Anomalies | `analyzer.detect_anomalies`, `_benford_test` | Benford reused; the rest re-implemented with disclosed methods and classes |
| Reconciliation | `registry.multi_pass_reconcile`, `reporter.generate_excel_workpaper`, `bank_reporter`, `ppt_reporter` | **Not replaced.** Now delivered through the chat and the artifact service |
| Workpaper/PDF generators | `generate_excel_workpaper`, `generate_pdf_report`, `generate_reconciliation_pptx` | Reused through `ArtifactService.create`; a streaming writer was added only for data results |
| Persistence | Platform SQLite (evidence hashes) | Evidence IDs and SHA-256 reused as lineage keys; datasets live in a separate `audit_output/datasets.sqlite3` and artifacts in `artifacts.sqlite3`. **The platform database schema is unchanged** |
| Output delivery | `/api/download?name=` (global, flat, not engagement-scoped); run exports only through the reconciliation screen | Replaced by one engagement-scoped artifact service |

**Why files did not come back from chat (traced end to end)**

1. Intent: any "create/generate/export … Excel/workbook/report" request was routed to `export_unsupported`, which answers "not available in this chat yet, so nothing was created… available from their own screens". No tool ran.
2. Tool selection: even for the deterministic reconciliation route, the assistant forced `export_excel=False`, and the Excel/PDF tools are not in the assistant's allowed tool set.
3. Output: the generators write into a flat output folder with no engagement or session link.
4. Delivery: the only download route (`/api/download?name=`) is global and not engagement-scoped; the reconciliation export route works only for runs saved from the reconciliation screen.
5. Frontend: the chat reads download links only from `tool_result` events (`preview.data.download_url`, `.artifacts`, `.generated_files`); the `final` event carries no file information, and no file-producing event was ever emitted from the assistant.

**What was built**

- `ArtifactService` (`audit_output/artifacts/<engagement>/<artifact>/<file>`, 0700): `create(generator)` / `adopt(existing file)`; checks the file exists, is non-empty, is a valid package for its type (zip structure for xlsx/docx/pptx, `%PDF`, JSON parse), records SHA-256 and size, and reports `READY` only then; otherwise `FAILED` with the reason and no download. Downloads are resolved by artifact record and the caller's engagement, never from a client path or name; size is re-checked at download.
- Chat delivery: files appear as `tool_start`/`tool_result` (`tool: "create_file"`) events (rendered by the existing interface without change) and as `final.artifacts[]`. Several files per turn are supported; failures are explicit.
- Reconciliation in chat now generates the existing workbook (and a PowerPoint when asked) and attaches them. The result states that the reconciliation engine has not had an independent accuracy assessment.
- Data engines (`audit_agent/data/`): streaming loader with generic header detection and row locations; profiling with a documented quality score; quality detection separate from cleaning proposals and approved application (always a new dataset; originals untouched); typed transformation engine (22 validated operations, no code/SQL/shell); dataset comparison (exact / normalised / fuzzy candidate / ambiguous / unmatched, never silently confirmed); relationship discovery and joins with preview, cardinality and row-multiplication guard; anomaly detection with four finding classes and disclosed methods; natural-language planner (typed plan, validation, deterministic execution, result checks, explanation, clarification instead of guessing).
- Orchestration: `task_router` gained `generate` (xlsx/csv/pdf) and `requested_output`; `_dispatch_turn` calls `data_tools.run_data_request` when the selected evidence is tabular and the request is a data request, else the existing paths run unchanged.

**Chat capabilities (smoke-verified through the real HTTP server, synthetic files, model stubbed to fail if called)**

Total, average, count, top N, group by, monthly/quarterly/yearly trend, year-over-year, amount filters, duplicates, missing values, anomalies, unusual months, actual vs budget, combine files, compare two files / unmatched items, clean (proposal, then "apply the safe steps" in the same session), management/data summary, profile; plus "export that result as CSV/Excel", PDF, and reconciliation workpaper. Ambiguous columns, datasets or keys produce a clarification (`NEEDS_INPUT`) instead of a guess.

**Files**

New: `audit_agent/data/{__init__,values,loader,store,ingest,profile,quality,transform,compare,relationships,anomaly,planner}.py`, `audit_agent/platform/{artifacts,datasets}.py`, `audit_agent/agent/data_tools.py`, `audit_agent/tools/workbook.py`, `tests/test_phase_b.py`.
Modified: `audit_agent/agent/{engagement_assistant,task_router}.py`, `audit_agent/data/profile.py`, `audit_agent/web/{platform_api,server}.py` (artifact and `/data/` routes, `FileResponse.content_type`, `nosniff`), `tests/test_phase_a.py` and `tests/test_stage1_security.py`, `tests/test_reconciliation_golden.py` (expectations changed on purpose: a file request is now fulfilled, the reconciliation turn now also runs `create_file` and returns `artifacts`).

**Database changes:** none to the platform database. New files `datasets.sqlite3` (datasets, per-dataset row tables, operations, proposals, matches) and `artifacts.sqlite3`, both created on first use, mode 600. Rows are stored once per dataset; derived datasets keep lineage text (`dataset:row`) rather than copies of the source file.

**Verification (basic, as instructed):** compile/import; full suite in an isolated copy **239 run, 0 failed, 1 skipped**; `tests/test_phase_b.py` (8) and `test_phase_a.py` (18) pass. One smoke per capability and one end-to-end chat workflow through the real server: upload → question → analysis → Excel workpaper → authorised download → follow-up export in the same session → reconciliation workpaper (30-sheet workbook) opens and downloads. Authorisation checked: other engagement 404, client 403, signed-out 401, path traversal 404.

**Not verified / limits (read before relying on it)**

- Not run on real client data, large files (the 500,000-row table cap and 5,000,000-cell join cap are untested at scale) or on the 8 GB machine; memory use is bounded by design (streaming, Decimal sums, 300,000 distinct keys per column), not measured.
- Reconciliation accuracy is **not** assessed (planned for the final phase). The ambiguity of book/statement roles still depends on file names and column words (the existing logic).
- Natural-language understanding is rule-based. Wording outside the patterns falls back to the existing document route, not to a guess. The optional model-written plan (validated by `validate_plan`) is not wired in.
- A follow-up question after cleaning still runs on the original evidence; cleaned datasets are not yet selectable as evidence in chat.
- Fuzzy matching is bounded (3,000 unmatched rows per side) and skipped, with a disclosure, beyond that. `.xlsb` is not supported by the new loader; PDF, Word and PowerPoint tables are not loaded as datasets.
- Word and general PowerPoint generation is not built (Phase D); reconciliation PowerPoint works through the existing generator. Document-only evidence cannot be exported to a workbook yet.
- Anomaly methods are statistical or rule-based prompts for review; none says anything about intent.
- Quality score weights are a documented judgement, not a standard.
- Corrected on 2 Dec: the interface **has** integrated the artifact contract (see the integration closeout below). It still needs two route corrections for the optional dataset views.

**8 GB M1 notes:** streaming reads/writes in 5,000-row batches, write-only Excel writer, per-dataset SQLite tables, no full-dataset text to the model, caps disclosed in results.

**Run:** `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest tests.test_phase_b tests.test_phase_a`. Full suite: copy the project without `.git`, `.env`, `audit_output`, `vendor`, `sample_audit_data` and run `python3 -m unittest discover -s tests` there (one existing test writes into `audit_output/`).

**Phase C: not started at the time of this report; see the Phase C report below.**

### Phase B integration closeout (backend, 2 Dec)

Method: current backend code, a live run of the real server (synthetic files, model stubbed to fail if called), and `audit_agent/web/static/index.html` / `FRONTEND_AUDIT_REPORT.md` §22 read side by side. No feature was added and no frontend file was edited.

**One backend fix (additive, confirmed defect):** the interface's "Inspect dataset" button reads `evidence_id` from the analysis payload, which the backend did not send, so the button could never appear. `analyze_dataset` `tool_result` data and `final.analysis` now also carry `evidence_id` (the first source's evidence ID) and, in the tool result, `dataset_id`. Phase A/B tests pass (26).

**Confirmed contract (current code)**

*Chat stream* (`POST /api/engagements/{id}/assistant/turn`, `text/event-stream`). Every event also carries `schema_version`, `turn_id`, `seq`, `session_id`. A data+file turn emits, in order: `clarity`, `status`, `tool_start`/`tool_result` for `load_datasets`, `status`, `tool_start`/`tool_result` for `analyze_dataset`, `tool_start`/`tool_result` for `create_file`, `final`. Other turns add `apply_cleaning`; clarification turns stop after `analyze_dataset`.
- `tool_start`: `{call_id, step, tool, arguments}`. For `create_file`, `arguments = {filename, file_type}`.
- `tool_result`: `{call_id, step, tool, arguments, ok, preview, preview_truncated, data}`. On success `preview = {data: {...}}` and `data` is a **deprecated alias of `preview.data`** (kept for one release; read `preview.data`). On failure `preview = {error}`, plus top-level `error` and `error_code`; there is no `data`.
- `create_file` success `data`: `{filename, download_url, artifact_id, file_type, size_bytes, artifacts: [Artifact]}`. Failure: `ok:false`, `error` = `"<filename>: <reason>"`.
- `load_datasets` data: `{datasets: [{dataset_id, name, kind, version, evidence_id, sheet, rows, columns:[{index,name,type}], status, parents, created_at, scope, warnings, header}], skipped: [{evidence_id, filename, reason}]}`.
- `analyze_dataset` data: `{plan, result, checks, evidence_id, dataset_id, duration_ms}` where `result.kind` is `scalar | table | findings | comparison | summary | cleaning_proposal` (tables: `columns`, `rows` first 20 here, `row_count`, `dataset_id`). Clarification: `{status:"needs_clarification", question, options}`.
- `final`: `{content, session_id, status, evidence_references, analysis?, artifacts?, clarification?, cleaning?}`. `status` is one of `COMPLETED`, `COMPLETED_WITH_WARNINGS` (a result check failed or some files failed), `FAILED_OUTPUT` (no file created), `NEEDS_INPUT`, `UNSUPPORTED`. `analysis = {plan, result, checks, sources, assumptions, limitations, operation_id, dataset_id, evidence_id}`; `clarification = {question, options, field}`.
- **There is no `artifact` event.** Files are the `create_file` tool events and `final.artifacts`. The interface's `name === 'artifact'` handler is never triggered.

*Artifact* (every item of `final.artifacts` and `create_file` `data.artifacts`): `{contract_version:1, artifact_id, filename, file_type, mime_type, size_bytes, status (READY|FAILED), error, kind, description, download_url, engagement_id, session_id, turn_id, lineage:{evidence_ids, dataset_ids, operation_id, generator}, sha256, created_at, completed_at}`. `download_url` is `null` unless `READY`. Failed artifacts have `size_bytes: null`.

*Artifact routes* (audit team only):

| Route | Result |
|---|---|
| `GET /api/engagements/{eid}/artifacts?session_id=&limit=&offset=` | `{artifacts:[Artifact], total}` (newest first; limit 1 to 200) |
| `GET /api/engagements/{eid}/artifacts/{artifact_id}` | `{artifact}` |
| `GET /api/engagements/{eid}/artifacts/{artifact_id}/download` | File bytes; `Content-Type` = the artifact's MIME type, `Content-Disposition: attachment; filename="..."`, `X-Content-Type-Options: nosniff`, `Cache-Control: no-store` |

*Download authorization (verified live unless marked):* `Authorization: Bearer <token>` (also `X-Genesis-Token`, or the session cookie, which I did not exercise in this smoke). Signed out: 401. Not `ADMIN`/`AUDITOR` (client): 403. Engagement the user cannot access: 403. Artifact exists but belongs to a different engagement than the URL: 404 (existence not disclosed). Path traversal in the ID: 404. Not `READY` or size changed since creation: 409. Stored file missing: 404. Any audit-team user with access to the engagement may download any artifact of that engagement. Every successful download is written to the audit log (`artifact_downloaded`).

*Dataset routes* (audit team, engagement-scoped, **dataset IDs, not evidence IDs**; dataset IDs come from `load_datasets`, `final.analysis.dataset_id` or the list route): `GET /api/engagements/{eid}/data/datasets`, `.../data/datasets/{dataset_id}`, `.../datasets/{dataset_id}/rows?offset=&limit=`, `.../datasets/{dataset_id}/anomalies`, `.../data/history`, `.../data/comparisons/{id}/matches`; `POST .../data/transform`, `/data/relationships`, `/data/join`, `/data/compare`, `/data/cleaning/propose`, `/data/cleaning/{proposal_id}/apply`, `/data/datasets/{dataset_id}/export`. Body and response fields are in C9. Errors: `{"error": message}` with 400 (invalid request, including rejected operations) or 404.

**Frontend report §22 against the backend** (historical comparison; the two rows about `pendingEndpoint` routes and the "pending" statement are superseded by §23, see the update below)

| §22 / frontend | Backend | Result |
|---|---|---|
| `create_file` `tool_start` shows a "Generating" card, `tool_result` ok/error updates it, no download on failure | Same shapes (above) | **Match** |
| `final.status` banners for `COMPLETED_WITH_WARNINGS` / `FAILED_OUTPUT`; `final.artifacts`; `final.analysis` | Same | **Match** |
| `analyze_dataset` renders `table`, `findings`, `comparison`, `cleaning_proposal`, `checks`; clarification option pills | Same fields; `scalar` and `summary` results have no card and appear in `content` only | **Match** (cosmetic gap) |
| Authenticated blob download with Bearer | Backend accepts Bearer, returns the right type and name | **Match** |
| "Inspect dataset" button (`d.evidence_id`) | Missing before this closeout | **Fixed in backend** |
| §22.4 pending route `/api/engagements/{eid}/datasets/relationships` | Does not exist (404). Real route is `POST /api/engagements/{eid}/data/relationships` with `{left_dataset_id, right_dataset_id}` | **Frontend correction** |
| §22.4 pending route `/api/engagements/{eid}/datasets/{evidence_id}/clean-preview` | Does not exist (404). Real routes: `POST .../data/cleaning/propose` `{dataset_id}` then `POST .../data/cleaning/{proposal_id}/apply`; preview of transformations is `POST .../data/transform` with `preview:true` | **Frontend correction** |
| §22.4 says these endpoints are "pending" | Implemented, under `/data/` | **Stale in §22.4** |
| Optional `#/data` page uses evidence preview, `procedures/run` (`profile_dataset`) and reconciliation calls | None of the `/data/...` routes is called | **Not integrated** (optional; chat is the path) |
| `name === 'artifact'` event handler | Never emitted | Dead code, harmless |
| Reading `p.data` for tool results | `data` is a deprecated alias of `preview.data` | Prefer `preview.data`; `p.data` still works now |

**Frontend corrections needed (Antigravity) — as found on 2 Dec before §23; status in the update below:** (1) change the two `pendingEndpoint` paths and parameters to the `/data/relationships` and `/data/cleaning/propose` + `/apply` routes above, using dataset IDs; (2) read `preview.data` (falling back to `data`) and remove the unused `artifact` event handler or leave it as dead code; (3) optional: render `scalar` and `summary` results, and offer only non-numeric columns in group-by clarification (the backend currently lists numeric columns too; a minor backend quality issue, not changed here).

**Not done and not verified:** I did not run a browser; FRONTEND_AUDIT_REPORT.md §22.3 is Antigravity's own result. The session-cookie download path was not exercised.

#### Update after FRONTEND_AUDIT_REPORT.md §23 (later on 2 Dec)

**§23 supersedes the pending-dependency notes.** The earlier statements that dataset relationship and cleaning/transformation endpoints are "pending" (FRONTEND_AUDIT_REPORT.md §22.4) and my own list of frontend corrections above describe the state before §23. They are kept as the record of what was found. Where they conflict with §23 and the current code, §23 and the current code apply.

**Attribution.** The browser results in §23.1 (nine scenarios, Chrome DevTools Protocol, an isolated server on `127.0.0.1:8789`, including the multi-file turn, reload/replay, the failed-artifact card and the 403 download toast) are **Antigravity's results, from its own report. I did not run a browser and did not re-run those scenarios.** What I did do is read the current `index.html` against the backend routes (below) and run the backend contract smoke earlier. I did not run any tests for this update.

**Status of the items from the closeout (checked against the current `index.html`):**

| Item | Status | Basis |
|---|---|---|
| Replace the `pendingEndpoint` paths with `/data/relationships` and `/data/cleaning/propose` + `/apply`, using dataset IDs | **Completed by Antigravity** | The `#/data` view now has `dataDatasets` (`GET .../data/datasets`), `dataRelationships` (`POST .../data/relationships`), `dataCleaningPropose` and apply (`POST .../data/cleaning/propose`, `.../cleaning/{proposal_id}/apply`), `dataTransform` (`POST .../data/transform`); the old `/datasets/relationships` and `clean-preview` paths no longer appear in the file. §23.2 lists them; §23.1 scenarios 7 and 8 are its browser results |
| §22.4 "relationship and cleaning endpoints pending" | **Superseded** | Implemented in the backend under `/data/`; now called by the interface |
| "Inspect dataset" needs `evidence_id` | **Completed in the backend** (earlier this day) | Unchanged |
| Multiple artifacts in one turn, reload and history replay, failed-artifact card without a download button, download error handling | Reported **by Antigravity** (§23.1 scenarios 3 to 6); backend side verified by me earlier for multiple files, `FAILED` status, 401/403/404/409 | Browser behaviour not re-run by me |
| Read `preview.data` rather than the deprecated `data` alias | **Still open (optional)** | The interface still reads `p.data \|\| p.preview` (live) and `ev.data \|\| ev.preview` (replay). This works while the alias exists; the alias is documented as kept for one release |
| Unused `artifact` event handlers | **Still present (harmless)** | Two handlers remain; the backend never emits that event |
| Render `scalar` and `summary` results | **Still open (cosmetic)** | They appear in `content` only |
| Group-by clarification offers numeric columns | **Still open (backend, minor)** | Not changed |
| Document API (C7), `final.answer`, `final.coverage` | **Still not called or rendered** | No call to `/api/engagements/{id}/documents` and no use of `final.answer` or `final.coverage` found in the current `index.html` |

**Scope note.** §23 confirms the optional `#/data` view uses the `/data/...` routes. That view is a contextual inspection page, not the primary workflow; the central chat remains the way to start analyses and files, as directed. Nothing in this update changes the backend or the contract (C8, C9).

### Phase C completion report: central agent orchestrator (backend)

**What already handled orchestration (inspected first).** One request mapped to one route: `task_router.plan` read the wording and chose a single action; `_dispatch_turn` then ran exactly one of document inspection, verified document answers, the data engines (`data_tools.run_data_request`), the existing reconciliation dispatch, or the tool-using model turn. Progress was `clarity` and `status` events plus `tool_start`/`tool_result` pairs; errors and unsupported work ended the turn with `error` or `final`; clarification existed only for a single data question (`NEEDS_INPUT`) and was **stateless**: the user's answer arrived as a new, unrelated message (a Phase B gap, fixed below). Bank/book reconciliation was one function that parsed, reconciled, built the text and finished the turn, so it could not be one step of anything. A compound request ran only the first job it matched.

**Smallest changes made**
- `audit_agent/agent/orchestrator.py` (new): turns a compound request into ordered steps with dependencies, runs them through the existing engines, reports each step's own status, and builds the final outcome. Rule-based and deterministic; no model call, no generated code, SQL or shell. A request is orchestrated only when it names two or more different jobs on tabular evidence (for example compare + reconcile + explain + file). One job plus a file, and all other requests, keep their existing routes unchanged.
- Capabilities (existing engines only): `compare` (Phase B dataset comparison), `reconcile` (the existing multi-pass engine, unchanged), `analyze` (Phase B planner), `explain` (fixed template over the engines' output; facts first, possible causes labelled as not established), `generate` (existing workpaper generators and the artifact service).
- `engagement_assistant.py`: reconciliation split into `_reconcile_core` (parse and reconcile, emits the same tool events, never finishes the turn) and the original function, now a thin wrapper that produces the same reply (the golden reconciliation test is unchanged); `_continue_or_orchestrate` (resume or run a plan); `_remember_pending` (state stored in the session file; not returned by the session read endpoint); `_fail_assistant_turn` accepts `orchestration`.
- Clarification is now stateful for single-step data questions and reconciliation role questions as well as plans: the next message in the same session answers it (a column or file name, "X is the bank book", "Code = Code"); a message that does not answer it starts a new task and the question is dropped. `planner.build_plan` and `DataService.analyze` accept `hints` for that.
- `events.py`: additive constants and `validate_event` rules for `plan`, `step` and `final.orchestration`.
- `tests/test_phase_c.py` (15 tests).

**Status rules (what the turn may claim).** A step is `completed` only when its engine returned a result and that result passed a structural check (reconciliation counts present, analysis checks passed, files exist and are valid packages); `partial` when something was produced with a stated gap; `needs_input` when evidence or a mapping is ambiguous; `unsupported` when no engine can do it; `failed` when an engine errored; `skipped` when a step it depends on did not complete. "Completed" does not mean the reconciliation is accurate: its accuracy has not been assessed, and every reply that includes a reconciliation says so.

**Known limits (unchanged scope)**
- Only tabular evidence is orchestrated. A compound request that includes documents (PDF, Word, text) is not split; it follows the existing single-route behaviour (Phase A gaps remain: spreadsheets and scanned documents were not fully answered in the gate, and `.xlsb`, PDF/Word/PowerPoint tables are not loaded as datasets).
- Step wording is matched by rules; unusual phrasing falls back to the single-step path rather than being guessed. At most 8 steps.
- `explain` is a template, not a language-model narrative. Word and general PowerPoint output are not available (the step reports `unsupported`); PowerPoint works only for a reconciliation.
- Resume keeps compact results of finished `compare` and `analyze` steps only; a finished reconciliation is not carried over (it never waits on an answer).
- Cleaned datasets are still not selectable as evidence (Phase B limit). Passwords, the document API rendering and the Phase A gate gaps are untouched.

**Verification (focused, as instructed).** `tests/test_phase_c.py` (15) plus Phase A, Phase B, the reconciliation golden test and the Stage 1 security tests: **85 run, 0 failed**. Smoke through the real HTTP server (synthetic files, model stubbed to fail if called): (1) compound task "compare, reconcile, identify unmatched items, explain, prepare a workpaper" on a book and a statement: four steps ran in order, both files (`bank_book_reconciliation_workpaper.xlsx`, `comparison_workpaper.xlsx`) were created, downloaded with status 200, and every event passed `validate_event`; (2) clarification: two ambiguously named files stopped at the reconciliation step (comparison completed, explain and file skipped), "ledger_a is the bank book" in the same session resumed, did not re-run the comparison, and completed; the same answer in a new session was not applied; (3) failure and partial: a Word report request ended `PARTIAL` with the unsupported step named and no file; "prepare a spreadsheet" ended `PARTIAL` with the comparison workbook only and the reconciliation failure stated; reconcile-then-explain on files with no dates or amounts ended with `error` `plan_failed`, no files, the explain step `skipped`. Replay returns the stored `plan` and `step` events. **Not run:** the full 240-test suite after these changes, a browser or the frontend, large files, real client data, the 8 GB machine, and any accuracy assessment of reconciliation. Events published by `_reconcile_core` keep their earlier shape, so the single-step reconciliation reply is unchanged (golden test).

### Phase D completion report: output and workpaper generation (backend)

**What was confirmed in the code first.** Excel: `reporter.generate_excel_workpaper` and `bank_reporter` (reconciliation workbooks) and Phase B's `workbook.write_workbook`; CSV: `workbook.write_csv`; PDF: `reporter.generate_pdf_report` (plain Courier text only); PowerPoint: `ppt_reporter.generate_reconciliation_pptx` (reconciliation only); Word: none (the router answered "not available"). Installed: `openpyxl`, `python-pptx` (in `requirements.txt`), `lxml`, `xlsxwriter`, `Pillow`; **not installed:** `python-docx`, `reportlab`. **No dependency was added**: Word is written with the standard library (a `.docx` is a zip of XML), PDF with a small pure-Python writer, PowerPoint with the existing `python-pptx`, Excel with the existing write-only workbook writer. LibreOffice is on this machine and is used only by one test, which skips itself when it is absent.

**What was built (new package `audit_agent/output/`)**
- `model.py`: the neutral report model (cover, summary, steps, results, exceptions, evidence and lineage, assumptions and limitations, review) and the draft and caution wording.
- `build.py`: builds a report **only from results that already exist**: a data analysis outcome (`outcome_report`), the attached tables with no question (`dataset_report`: profile, quality issues, proposed cleaning, original data), a reconciliation result (`recon_report`), or an orchestrated task (`task_report`: step outcomes, reconciliation, comparison, analyses, exceptions). It copies numbers, rows and source row references from the stored results, lists each evidence file with ID, name, SHA-256 and version, the datasets loaded, and the operation IDs.
- `docx_writer.py`, `pdf_writer.py`, `pptx_writer.py`, `xlsx_writer.py`: one renderer per format from the same model. Word: styles, a header table, tables with repeating header rows, footer with the draft marker and page number. PDF: A4, headings, wrapped text, bordered tables with repeating headers, "page n of N". PowerPoint: cover, one slide per section, tables sized to fit, review slide. Excel: `Summary`, one sheet per result table (the full table streamed from the dataset), `Review`.
- `verify.py`: reads each file back and compares it with the report before the artifact is allowed to be `READY` (Excel sheets and row counts; Word XML, title, heading and table counts and last rows; PowerPoint slide count, title, review slide; PDF header, trailer, page count, cross-reference and title). A mismatch makes that file `FAILED` with the reason.
- `deliver.py`: renders the requested formats and delivers each through the existing `ArtifactService` (so storage, metadata, authorisation, `create_file` events, `final.artifacts`, downloads and replay are unchanged). File names are `<base>_workpaper.xlsx`, `<base>_report.docx`, `<base>_report.pdf`, `<base>_summary.pptx`, with bases `analysis`, `task`, `reconciliation` or the dataset name; artifact `kind` is `workpaper`, `report` or `presentation`.
- `task_router`: `requested_outputs(prompt)` (several formats in one request); Word, PowerPoint, PDF, Excel and CSV all route to `generate`; "from this Excel file" and similar phrases name an input and no longer trigger file creation. Only mapping requests still answer "not available".
- `data_tools` and `orchestrator` now build every file through the report model; the old per-format builders (`analysis_sheets`, `dataset_workpaper_sheets`, the plain-PDF adapter in the chat path) were removed, not duplicated. The legacy plain-text `generate_pdf_report` tool is unchanged for other callers.
- Reconciliation: the existing workbook (and deck when asked) are still produced by the existing generators and unchanged; a Word or PDF summary is built from the stored result (`_reconciliation_reports`), with the accuracy caution printed. In an orchestrated task that asks for a PowerPoint after a reconciliation, the existing reconciliation deck is the PowerPoint (no second deck is made).

**What a user can now ask in the chat (ordinary language):** "Create a Word report of this", "give me a PowerPoint summary and an Excel workpaper", "export that result as a PDF", "prepare a memo in Word", "make a presentation of the results", "turn that into slides", "reconcile these and give me a Word summary", "compare the files, reconcile them, explain the exceptions and prepare a Word report and a PDF". Several files in one turn; a failed format is reported and the others are still delivered; the step or turn becomes `partial` or `COMPLETED_WITH_WARNINGS`/`FAILED_OUTPUT` exactly as in C8 and C10.

**Review controls (unchanged).** Every file says it is a draft, carries blank reviewer fields and `Approval status: Not approved`, and is stored only as an audit-team artifact. Generation does not create, submit, approve or edit any workpaper: a test counts the workpaper register and its approved rows before and after a generation and finds them identical.

**Verification (focused, as instructed).** `tests/test_phase_d.py` (13 tests) and the earlier suites together: **98 run, 0 failed** (Phase A, B, C, D, the reconciliation golden test and the Stage 1 security tests). Checked with real generated files through the real server: Word and PowerPoint produced from a top-customers analysis carry the real result, the evidence file name, a SHA-256 and the draft and review wording; a follow-up "export that result as a PDF and an Excel workpaper" produced two files in one turn; a forced PowerPoint renderer crash gave a `FAILED` artifact (no download link) while the Word file was delivered and the turn ended `COMPLETED_WITH_WARNINGS`; a reconciliation Word summary contained the unmatched item and the accuracy caution; a compound task ended with the existing reconciliation workpaper plus Word and PDF reports; damaged files (a changed title, a cut PDF, a truncated deck) are rejected by the read-back; downloads give 404 for another engagement, 403 for a client and 401 signed out; the generated Word, PowerPoint and Excel files each open and convert in LibreOffice, and I looked at the converted pages of a real compound-task report, a sample deck and PDF.

**Limitations and not verified**
- Not opened in Microsoft Word, PowerPoint or Excel (none here); validity rests on the read-back checks and LibreOffice. The hand-written Word and PDF writers cover headings, paragraphs, bullets and tables only: no charts, images, templates, branding, comments or PDF/A.
- PDF text is limited to Windows-1252 (the rupee sign is written as "INR"); line wrapping uses approximate font widths. PowerPoint shortens cells to 38 characters and shows at most 10 rows per table and 24 slides (the file says so); Word and PDF show 50 rows per table; the full table is in Excel (up to 1,000,000 rows). Excel read-back counts every row up to 200,000 per sheet and only the first rows beyond that.
- A report needs a result or tabular evidence. A document-only request (PDF, Word or text evidence) is still not turned into a report (a Phase A gap). Orchestrated CSV works only when a finished step produced one table. Mapping to ledger accounts remains unsupported.
- Reports do not repeat the full reconciliation workpaper; that stays in the existing workbook. The reconciliation engine's accuracy has not been assessed.
- Not run: the full test suite after these changes, a browser or the frontend, large files, real client data, the 8 GB machine. The frontend needs no new events, but it matches file cards by file name, so a repeated name replaces an earlier card; it should key cards by `artifact_id` (U12).

### Phase D extension report: user-directed deliverables (backend)

**What was inspected first.** The verified document engine (Phase A: `_run_verified_documents`, `answering`, `retrieval`) already returns the real result of "summarise this agreement": items (parties, dates, fee, payment terms, confidentiality, termination, disputes) each with a status (`found`, `needs_review`, `not_found`, `not_found_in_reviewed`), the quoted wording, its page or section, and coverage (passages and pages read). It ended the turn with chat text only and had no way to produce a file. Reconciliation (existing engine, workbook and deck generators), the data engines, the report model and the artifact service were as built in Phase D. Libraries: `openpyxl`, `python-pptx`, `lxml`, standard library; no package was added.

**What was built**
- **Request reading** (`task_router.deliverables`): from the sentence, one entry per file `{format, style, content}`. The format comes from the words used; `style` (`prose`, `table`, `brief`) and `content` (`summary`, `matrix`, `findings`, `results`, `workpaper`) come from the words around each format, so one request can ask for different things in different files. A format with no words of its own inherits the previous entry ("findings as CSV, Markdown or plain text"). Anything left open takes the usual presentation for the format (Word, PDF, Markdown, text: prose; Excel and CSV: table; PowerPoint: brief). "From this Excel file" and similar phrases name an input and never create a file; plain questions are not file requests.
- **One report, shaped per file** (`model.shape`): the builders tag content as `narrative` (prose), `matrix` (the same facts as a table) or `findings` (items needing attention); each file keeps what its request needs. Results, evidence, caveats and the review block are always kept.
- **Document summaries** (`build.document_report`): built only from the engine's items. Each prose paragraph is the engine's verified wording with its file and page; each matrix row carries document, item, status, an extracted value (a candidate found by wording, shown beside its source text), the source text, the location and the evidence ID. Statuses are never softened: `Needs review` and `Not found` are stated, and "not found" is explained as "the wording search did not locate it, not that the document is silent". The coverage table says how many passages and which pages were read; partial coverage is repeated as a limitation. Evidence is listed with ID, name, SHA-256 and version. A requested summary of a contract covers its key items by default.
- **New renderers** (`output/text_writers.py`): Markdown, plain text and CSV, each read back before it is accepted. CSV carries one table: the one that matches the request (the matrix or the findings, else the first result table); it cannot carry prose.
- **Reconciliation:** the existing Excel workpaper and PowerPoint deck stay the way those files are produced (unchanged templates and calculations); Word, PDF, Markdown, text and CSV come from the stored result via the report model, with unmatched items in one table that names the side and the source row. **The user's files decide what is produced:** asked only for a deck, the user gets only the deck; asked for nothing specific ("reconcile these"), the Excel workpaper is still the default.
- **Orchestrated tasks** pass the same entries to the generate step (see C10): the task report carries the steps, reconciliation, comparison, analyses and exceptions in whichever formats were asked for.
- **Validation:** every file is read back against what it should contain (C11). The artifact service itself now also opens Office files with the library that reads them (workbook sheets, deck slides, Word body) and checks text files are valid UTF-8, so files made by the existing generators get the same check.
- **Bug fixed on the way:** the CSV writer wrote a lone apostrophe for every empty cell (its formula-safety check treated an empty string as a match). This also affected the earlier Phase B CSV export; empty cells are now empty. Excel files now get column widths and wrapped text.

**Supported formats (each is supported only because a real file is generated and read back):**

| Format | Content it can carry | Limit |
|---|---|---|
| `xlsx` | workpapers, result tables, clause matrix, coverage, evidence, review sheet; existing reconciliation workbook | every row of a result table up to 1,000,000; read-back counts every row up to 200,000 per sheet |
| `docx` | prose summaries, tables, exceptions, evidence, review | 50 rows per table, stated in the file |
| `pdf` | same as Word | 50 rows per table; Windows-1252 text only |
| `pptx` | brief summaries from the report model; the existing reconciliation deck | 10 rows per table, 24 slides |
| `csv` | one table (matrix, findings or result) | one table only |
| `md`, `txt` | prose, tables, evidence, review | 200 rows (Markdown) and 100 rows (text) per table, stated in the file |

**How a chat request chooses content and presentation, with the cases tested**

| Request | Files produced |
|---|---|
| "Summarize this agreement in clear paragraphs in a Word document." | Word: one grounded paragraph per item with its page; no matrix |
| "Give me a tabular agreement summary in Excel." | Excel: clause matrix with status, extracted value, source text, location; coverage; evidence; review |
| "Reconcile bank versus books and prepare the Excel workpaper." | the existing 30-sheet reconciliation workbook, only that |
| "Create a short PowerPoint of the reconciliation results." | the existing reconciliation deck, only that |
| "Give me the findings as CSV, Markdown, or plain text." | three files with the findings table (or an explicit "No findings" row) |
| "Put the narrative summary in Word and the clause matrix in Excel." | two different files in one turn |

**What was actually generated and validated (synthetic data, local model stubbed).** `tests/test_phase_e.py` (10) with the earlier suites: **109 run, 0 failed** (Phase A to E, the reconciliation golden test, the Stage 1 security tests). Real files were produced through the real server and downloaded: the Word agreement summary (opened and converted in LibreOffice; I looked at the pages), the Excel clause matrix (sheets `Summary`, `Clause matrix`, `Coverage`, `Evidence used`, `Review`), the three text files, the reconciliation workbook and the reconciliation deck (opened with `python-pptx`, at least two slides), and a forced Word failure (the Excel file was still delivered; the Word artifact is `FAILED` with the error and no download link; the turn is `COMPLETED_WITH_WARNINGS` or `PARTIAL`, never a plain `COMPLETED`). The workpaper register was counted before and after a generation and is unchanged. Downloads: 404 for another engagement, 403 for a client, 401 signed out.

**Remaining limits (read before relying on it)**
- A "paragraph summary" is the document engine's verified wording, one paragraph per item. It is not a free-form narrative written by a model, by design: nothing is paraphrased, so nothing can be invented. The summary is only as complete as the engine's answer; where only relevant passages were read, the file says so.
- Extracted values are pattern matches (dates, amounts, periods, party names after "between ... and"); when none matches, the cell is empty and the source text carries the fact.
- Summaries are built for documents the verified route reads (PDF, Word, text). Spreadsheets are treated as data. Scanned documents and the other Phase A gaps are unchanged.
- The reconciliation deck is a fixed template; "short" cannot shorten it. Its accuracy and the reconciliation engine's accuracy have not been assessed.
- When a request names a file but not what to put in it, the usual presentation for that format is used (Word, PDF, text: prose; Excel, CSV: table; PowerPoint: brief; a bare "report" about documents: Word; about tables: Excel; reconciliation with no format: the Excel workpaper). The assistant does not ask; a request with no recognisable format or deliverable word is treated as a normal question. An impossible combination fails that file with a reason (for example CSV for a result that has no table) and the others still arrive.
- Not opened in Microsoft Word, PowerPoint or Excel. Not run: the full suite after these changes, a browser, large files, real client data, the 8 GB machine.

### C10 Orchestration events (Phase C, additive, version 1 of this addition)

**Compatibility.** Nothing existing is removed or renamed. Interfaces that do not know `plan` or `step` ignore them and still see the existing `clarity`, `status`, `tool_start`, `tool_result` and `final` or `error` events, and `final.content` always contains a complete plain-text account of every step. `schema_version` stays 1. A turn that is not a compound plan emits none of the new events.

**Order of a plan turn:** `clarity`, `plan`, then for each step in order `step` (running), `status`, the tool events of that step, `step` (terminal state), and last `final` or `error`. Tool events between a step's `running` event and its terminal event belong to that step (steps run one at a time). Their `step` numbers are `10 x step index + n`; do not use them as plan step numbers. Steps that cannot run get a single terminal `step` event (`skipped`) with no `running` event.

**`plan`** (once per plan turn; persisted): `{plan_id, mode: "multi_step", total_steps, resumed: bool, evidence_ids: [id], steps: [{step_id, index, capability, title, depends_on: [step_id], status: "pending", clause}]}`. `capability` is `compare | reconcile | analyze | explain | generate`. `clause` is the part of the user's request the step answers. On a resumed turn the plan lists all steps again with `resumed: true`.

**`step`** (persisted): `{plan_id, step_id, index, total_steps, capability, title, depends_on, status}` plus by status:
- `running`: nothing further.
- `completed`: `summary` (non-empty: what was produced), optional `artifacts: [Artifact]` (C8), optional `carried_over: true` (finished in an earlier turn of this task; not run again).
- `partial`: `summary` and `detail` (the stated gap), optional `artifacts`.
- `needs_input`: `needs_input: {question, options: [string], field}`; `field` is `book | files | dataset | keys | group_by | measure | date_column`.
- `failed`: `error`. `unsupported`: `error` (why). `skipped`: `reason`.

**Step statuses:** `pending | running | completed | partial | needs_input | unsupported | failed | skipped`. Terminal: all except `pending` and `running`.

**`final`** for a plan turn (additive fields): `orchestration: {plan_id, status, total_steps, completed_steps, steps: [{step_id, index, capability, title, depends_on, status, clause, summary|null, error|null, needs_input|null, artifact_ids: [string]}]}`; `artifacts` (all files of the turn, C8); `clarification: {question, options, field, step_id}` when `status` is `NEEDS_INPUT`. `content` is the readable account: one line per step, the exceptions list, the files, and the reconciliation caution.

**Outcome of the whole task** (`orchestration.status`, and `final.status` where a `final` is sent):

| Rule | `orchestration.status` | Sent as |
|---|---|---|
| every step `completed` | `COMPLETED` | `final`, `status: COMPLETED` |
| any step `needs_input` (steps after it are `skipped`; finished steps keep their results) | `NEEDS_INPUT` | `final`, `status: NEEDS_INPUT`, `clarification` |
| otherwise at least one step `completed` or `partial` | `PARTIAL` | `final`, `status: PARTIAL` (new value; treat unknown statuses as a warning) |
| every step `unsupported` | `UNSUPPORTED` | `final`, `status: UNSUPPORTED` |
| nothing completed | `FAILED` | `error`, `code: "plan_failed"`, `retryable: false`, plus `orchestration` and the readable account in `message` |

**Dependencies:** `explain` depends on the nearest earlier `reconcile`, `compare` or `analyze`; `generate` depends on all earlier steps but runs when at least one of them completed (the gap is reported, the file is made from what completed); a step whose dependency did not complete is `skipped`. After a `needs_input`, every later step is `skipped` ("An earlier step needs your answer first").

**Partial failures:** a failed step never stops independent later steps unless it needs input. A file that could not be created is a `failed` Artifact (C8) and makes its `generate` step `partial` (some files) or `failed` (none).

**Clarification and resume.** The question is in the `step` event, in `final.clarification` and in `content` (options listed). The answer is the next message **in the same session** (`session_id` from the `final`): a name from `options`, a sentence naming a file and its role ("ledger_a is the bank book"), or a pair ("Code = Code"). The reply starts a turn with `plan.resumed: true`; steps finished earlier appear once as `completed` with `carried_over: true` and are not run again; the turn continues from the step that asked. A message that does not answer the question is a new task and the pending question is dropped; a different session never inherits it. The interface does not need to send anything extra: a button simply sends the option text.

**Replay.** `plan` and `step` events are stored with the session and returned, in order, by `GET .../assistant/sessions/{id}` like every other event; `status` events are live only. Sessions recorded before Phase C simply have none. The pending question lives in the stored session on the server and survives a page reload.

**Not changed:** engagement authorisation, evidence selection, artifact downloads (C8), the C9 data events inside an `analyze` step, session history (the user's message and one assistant message are stored per turn).

### C11 Task-result-to-file contract (Phase D; confirmed before any frontend work)

**Confirmed against the code on 2 Dec (what existed):** Excel — `reporter.generate_excel_workpaper` and `bank_reporter` (reconciliation workbooks, unchanged) and the Phase B `workbook.write_workbook` (analysis sheets); CSV — `workbook.write_csv`; PDF — `reporter.generate_pdf_report` (plain Courier text, no headings or tables, kept for legacy callers); PowerPoint — `ppt_reporter.generate_reconciliation_pptx` (reconciliation only); Word — none (the router answered "not available"). Installed: `openpyxl` 3.1.5, `python-pptx` 1.0.2 (in `requirements.txt`), `lxml`, `xlsxwriter`, `Pillow`. **Not installed:** `python-docx`, `reportlab`. No package is added: Word is written with the standard library (a `.docx` is a zip of XML) and PDF with a small pure-Python writer, both to the same level the existing PDF writer already works at. LibreOffice (`soffice`) is present on this machine and is used only by my smoke check to open the files; the product does not depend on it.

**Request.** The user asks in ordinary language in the chat: "prepare a Word report of this", "give me a PowerPoint summary and an Excel workpaper", "export that as a PDF". `task_router.requested_outputs(prompt)` returns every file type asked for (`xlsx`, `docx`, `pptx`, `pdf`, `csv`); a bare "workpaper", "workbook", "spreadsheet", "excel" or "report" means `xlsx`, "word", "docx" or "memo" means `docx`, "powerpoint", "presentation", "slides" or "deck" means `pptx`. Several types in one request give several files in one turn.

**Source of content: only results that exist.** A file is built from (a) results produced in this turn by the data engines or by orchestration steps (analysis, comparison, reconciliation, explanation, step outcomes), (b) the result of the previous turn when the user says "that result/table/analysis", or (c) for tabular evidence with no question, the dataset workpaper (profile, quality, proposed cleaning, original data). With none of these the turn answers `NEEDS_INPUT`. Nothing is written that an engine did not produce; numbers come from the stored results, not from a model.

**One neutral report model, four renderers.** `audit_agent/output/` builds a single `Report` (JSON-safe) from the results and renders it to each format, so a file's content does not depend on its type:

| Section | Content | Source |
|---|---|---|
| Cover | title, task as requested, engagement, generated time (UTC), requested by, status `DRAFT — not reviewed or approved` | request, session |
| Summary | the answer(s) in words | engine text |
| Steps | per step: status and what it produced or why not (orchestrated tasks) | C10 step results |
| Results | tables (columns, rows) with a stated row limit per format | engine results |
| Exceptions | unmatched and differing items with source row references | reconciliation and comparison results |
| Evidence and lineage | evidence ID, file name, SHA-256, version, sheet, dataset ID, operation ID, rows loaded | evidence service, datasets |
| Assumptions and limitations | assumptions, limitations, failed checks, truncation and load warnings, the reconciliation caution | engine output |
| Review | prepared by (GenesisAI draft), requested by, reviewed by / date / conclusion **left blank** | fixed |

**Row limits (stated in the file):** Excel — every row of a result table up to 1,000,000; Word and PDF — 50 rows per table; PowerPoint — at most 10 rows per table (fewer when the slide has text) and one slide per section, 24 slides at most. When a table is cut, the file says how many rows exist and where the full table is (the Excel file or the dataset).

**Validation before success.** `READY` is reported only after the artifact service's existence, size and package checks **and** a read-back of the content: Excel — expected sheets and row counts; Word — the XML parses and the title, the section headings and the table count match the report; PowerPoint — opens with `python-pptx` and has the expected slides; PDF — header, trailer, page count and the title in the page text. Any mismatch makes that file `FAILED` with the reason, the other files of the turn are still delivered, and the step or turn is `partial` or `FAILED_OUTPUT` as in C8 and C10.

**Review controls.** Every file is marked draft, carries blank reviewer fields and the review caveats, and is stored only as an engagement artifact (audit team only, C8). Nothing is written to the workpaper register: no workpaper is created, submitted, approved or edited by generation, and approval remains a separate action in the existing workflow.

**Evidence lineage.** Every artifact records `lineage.evidence_ids`, `dataset_ids`, `operation_id` and `generator` (C8), and the same references appear inside the file (Evidence and lineage).

**Reconciliation.** The existing reconciliation workbook and PowerPoint generators stay the way a reconciliation workpaper is produced. Word and PDF summaries of a reconciliation are built by the report model from the stored result; no reconciliation calculation is touched or repeated, and the engine-accuracy caution is printed in every such file.

**Built as confirmed above; file names** are `<base>_workpaper.xlsx`, `<base>_report.docx`, `<base>_report.pdf`, `<base>_summary.pptx` (artifact `kind`: `workpaper`, `report`, `presentation`). **Not in this slice:** charts and images, user templates and branding, comments or tracked changes, PDF/A, non-Latin characters in PDF (the rupee sign is written as "INR"), reports from document-only evidence (PDF, Word, text), and writing into the workpaper register.

### C12 Deliverable request contract (Phase D extension; confirmed before any frontend work)

**Request to files.** The backend reads the chat sentence into `plan.deliverables`: a list of `{format, style, content, inferred}`; `format` is `xlsx | docx | pdf | pptx | csv | md | txt`, `style` is `prose | table | brief`, `content` is `summary | matrix | findings | results | workpaper | null`, `inferred` is true when the format was guessed from a bare "report" or "summary". The interface sends nothing new: the same turn request, the same events.

**Artifact contract: unchanged (C8, version 1).** Files still arrive as `create_file` tool events and `final.artifacts[]`; statuses, `error`, `download_url`, lineage, authorisation and replay behave as before. Additive values only: `file_type` may now also be `md` or `txt` (and `csv` for report tables); `mime_type` is `text/markdown; charset=utf-8`, `text/plain; charset=utf-8` or `text/csv; charset=utf-8` for those; `kind` is `workpaper | report | presentation | export`. `final.status` for a request with files: `COMPLETED_WITH_WARNINGS` when some files failed, `FAILED_OUTPUT` when none were created, otherwise the engine's own status (a document answer can still be `PARTIAL` or `NOT_FOUND`; the file records that). `final.answer`, `final.coverage` and the other fields of a document answer are unchanged and unaffected by the files.

**File names** are `<base>_<role>.<ext>`; the base is `agreement`, `document`, `analysis`, `task`, `reconciliation` or the dataset name, and the role is the requested content (`summary`, `matrix`, `findings`, `results`, `workpaper`) or the format's usual role (`report`, `workpaper`, `summary` for decks, `table`). Names repeat across turns, so cards must be keyed by `artifact_id` (U12).

**Content rules the files follow:** prose files carry only verified wording with its source; table files carry the matrix; findings files carry items that were not found, need review or were not read (or an explicit "No findings" row); a workpaper carries everything; evidence, coverage, caveats and the blank review block are always present. A file's numbers and quotations are copied from the engine results; none is calculated or written by generation.

### C13 Chat workpaper delivery and the bank / GST / ROU tools (implemented 2 Dec)

#### C13.1 The defect: "asks for a workpaper in chat and does not reliably receive the file"

**Flow traced** (message → routing → capability and evidence → engine → writer → saved file and validation → `ArtifactService` record → SSE and persisted events → download): `task_router.plan` → `engagement_assistant._continue_or_orchestrate` → `_workpaper_target` → `registry.multi_pass_reconcile` / `data_tools.make_artifact` → `bank_reporter` / `data_tools` writers → `ArtifactService` (existence, size and package checks, read-back) → `tool_result` `create_file` and `final.artifacts` → `GET .../artifacts/{id}/download`. Reproduced with the current code and real-size synthetic input (about 15,000 workbook cells across 30 sheets).

**Confirmed causes, in the order they bite:**

| # | Stage | Cause | Evidence | Fix |
|---|---|---|---|---|
| 1 | Process | The server answering the browser was an **old process** (started 00:41 on 2 Dec, PID 15056) that did not contain the delivery code; nothing told anyone | `ps` start time against file times; the app had no way to say what it was running | New public `GET /api/server/status` (start time, whether source files changed since start, feature flags; no file names) and the same, with changed file names, in the admin `GET /api/health` under `server`. **The process has to be restarted** |
| 2 | Writer | The bank workpaper writer built one openpyxl style object per cell, **135 s** for a real-size reconciliation (260 s on another run), with no event while it ran, so the browser connection looked dead and users gave up or retried | Per-stage timing: reconcile 2 s, writer 135 s. Profile: one `Font`/`Alignment`/`PatternFill`/`Border` object per cell across 14,885 cells | `bank_reporter.style_of` builds one prototype cell per style and `stamp` copies its style ids onto each cell. **18.8 s end to end** on the same input. Output identical to the original: 30 sheets, 14,885 cells, 0 differences (cell values, formulas, number formats, fonts, fills, borders, widths, merged cells) |
| 3 | Silence | A long synchronous stage produced no events | — | `data_tools._with_progress` runs the writer in a thread and sends a `status` event ("Writing …", then "Still writing … (N s)") every 4 s; an exception in the writer is re-raised, so the file is `FAILED` with the reason, never silently missing |
| 4 | Routing | A bare "prepare the workpaper" produced per-file **data** workpapers instead of the reconciliation; "Do the bank reco and give me the file" was read as a question (the word "do"); "reco" and "I need the Excel workpaper for the bank reconciliation" did not reach the reconciliation | `tests/test_workpaper_delivery.py` phrasing cases | `_workpaper_target` returns `reconcile`, `data` or `ask`; with two files whose roles are unclear it **asks in chat** (`field: workpaper_type`) instead of guessing; `_IMPERATIVE_DO`, `reco` and the "I need / give me … reconciliation" pattern added; a follow-up "Now prepare the workpaper" re-uses `session["last_reconciliation"]` |
| 5 | Answer | The chat said "100 confirmed matches" for 250 | Count taken from the truncated list | Count read from `engine_data["confirmed_match_count"]` |
| 6 | Wording | A data workpaper did not say it was not a reconciliation | — | The answer now says "I made a **data workpaper** … It is not a reconciliation" |
| 7 | Routing (found in use, after the restart) | "summarize and give me the word file" and "give me word fileplease" returned only the text answer: the file-request pattern for "give me …" accepted `Word document / report / memo / summary / version` but **not `Word file` or `Word doc`**, so no file was planned, and a glued "fileplease" matched nothing. Seen in your browser on 2 Dec (a loan-agreement summary with no Word file) | Planner returned `[]` deliverables for both phrases | `task_router`: `Word file` and `Word doc` added to the "give me" pattern; `split_prompt` separates a glued "please/pls/thanks" from a file word. Both phrases, with the interface's response-preferences block, now give one READY Word file (`tests/test_phase_e.py`, 2 new tests). Suite 303 passed, 1 skipped |

**Not the cause (checked):** the artifact service, the download route, authorisation (other engagement 404, client 403, signed out 401), event persistence and replay, and the front-end card handling all worked on the files that were produced.

**What success now means, and is tested:** the file exists on disk, passes the artifact checks and a read-back, is recorded `READY`, appears in `tool_result` and `final.artifacts`, is present in the replayed session, and downloads for the same engagement's audit users only. A failed writer gives `status: FAILED` with `error` and `final.status` `COMPLETED_WITH_WARNINGS` or `FAILED_OUTPUT`; the answer never says a file was made when it was not.

#### C13.2 What was integrated from the BOTS reference tools

The BOTS files were **only read** (their modification times predate this work; no tool call of this session wrote to them). No standalone HTML, embedded vendor bundle, Cognito sign-in or browser-local client store was copied. Authentication, engagement scope and evidence isolation are GenesisAI's own.

| Capability | BOTS source | What is integrated | What is **not** |
|---|---|---|---|
| Bank vs books | `Bank book reco/index.html` (142 KB JS engine) | **The existing Python engine and workbook are kept** (`registry.multi_pass_reconcile`, `bank_reporter.py`; calculations untouched, golden tests unchanged). Of the reference's fixed sheet names, 9 are present in the workpaper: Read Me, Summary, Report, Report BS vs BB vs PR, Bank vs Books, Books vs Bank, Groups, Reversals, Cheque deposits (plus Q1–Q9, Mapped lines, Checks we ran, Verification, Files used, and others that were already there) | The reference's own JS engine was **not ported**. Sheet names in the reference list that the Python workpaper does **not** have: "What we corrected", "Bank statement working", "Bank statement (combined)", "Bank book (combined)" and the reference's `Vendor …` working sheets (compared by name only). The Python workpaper has its own extra sheets (Main Sheet, Bulk Entries, Things to check, Queries). Matching and verifier rules are therefore those of GenesisAI's engine, not a re-implementation of the BOTS one |
| GSTR-1 vs GSTR-3B | `GST_Audit_Suite.html` | Join on GSTIN + period, ₹2 tolerance per tax head, status rules (Matched / Short / Excess / only-in-one), GSTIN and period parsing, state-code names. `finance/gst.py`, `finance/gst_workbook.py`. Workbook sheets: Cover, GSTR-1 vs 3B, Audit Procedures, Source files. The `GSTR-1 vs 3B` sheet follows the reference banner, header band, status fills, totals and number format | Amendment tables, HSN and ledger tabs, ITC tables; multi-GSTIN consolidation views |
| GSTR-2B vs purchase register | same | Invoice keys (raw, punctuation-free, FY-stripped, normalised), document classes, GSTIN keys (full, mod, PAN), tolerance ₹10, pair scoring into **Absolute / Potential / Mismatch**, one-token-away rule, vendor summary. Workbook sheets: Cover, Reconciliation, In Books Only, In 2B Only, Vendor GSTIN Summary, Source files. The portal sheet holding the invoices is found by its headers | Manual-match screens, ITC-availability analysis beyond the portal's own flag, IMS, and reading the amendment (`B2BA`) and credit-note (`CDNR`) sheets as separate tables (not implemented; only the sheet with the invoice headers is read) |
| ROU leases (Ind AS 116) | `ROU_Master_Bot.html` | Advance and arrears payments, fixed, custom-step and none escalation, reassessments (rent and term), opening balances for leases already running, calendar-month basis, IDC and incentives, current / non-current split, maturity table. `finance/rou.py`, `finance/rou_workbook.py`: workbook sheets: Summary, one `Sch n <lease>` sheet per lease with **live formulas** and the reference's section order, P&L Impact (FY-wise), Balance Sheet, Journal Entries, Maturity Profile, Source files | Lessor accounting, sub-leases, modifications beyond the two reassessment types, journal export |

**Reference quirk, kept and flagged.** For rent paid in advance, the BOTS ROU tool charges interest on the *opening* liability and then forces the closing balance to nil by letting the last month's interest go **negative**. I reproduced it as the default (so results agree with the tool the team already uses) and **every affected output says so**: "The closing liability was 32,339.09 after the last payment and was forced to nil through the last month's interest (1,061.46 became -31,277.63) …". Saying "with corrected interest" (or the option on a lease row) switches that lease to interest on the balance after payment: closing liability 0, no negative interest, no warning.

**Output formats.** Excel workpaper by default; the user's sentence chooses others exactly as in C12: Word or PowerPoint summaries, CSV tables, Markdown or text narratives, PDF, several files in one turn. A format counts as supported only after a real file was generated and read back (C11).

**Inputs and asking.** Columns are matched by name patterns and **never guessed**: unrecognised columns give `error: missing_columns` ("… The columns I saw are: … Nothing was produced"). Two return files whose roles cannot be told apart give `NEEDS_INPUT` (`field: gst_roles`; answer "returns_a is the GSTR-3B"). A lease given in chat is read for start date, term, rent, escalation, IBR and timing; whatever is missing is asked (`field: lease_inputs`, then `reporting_date`) and the answers are accumulated across turns. Lease rows from a register file use the same column matching. Dates are day-first (`03-04-2025` is 3 April), as the reference reads them.

**Contract (additive, no new event name).** `final.finance = {kind: gst_1_3b | gst_2b | rou, summary, assumptions, limitations, warnings?, rows?}` (rows: at most 200, status only); `final.artifacts` as in C8; status `COMPLETED`, or `COMPLETED_WITH_WARNINGS` when a file failed or the tool raised a review flag (for example the advance-interest note). Every finance answer ends with the caution that the workpaper applies the rules of the reference tool it was ported from and has **had no independent accuracy assessment**. Review status on the files is draft.

#### C13.3 Verification (2 Dec, run here; nothing below was assumed)

| Check | Result |
|---|---|
| Bank workbook, new writer against `HEAD`'s writer, cell for cell | 30 sheets, 14,885 cells, **0 differences** (compared with `repr` of each style, since openpyxl style proxies compare by identity) |
| Bank workpaper time, real-size synthetic input | 135 s → **18.8 s**; a `status` event every 4 s while writing |
| ROU engine against the reference JavaScript (extracted read-only from the BOTS file, run in Node with `TZ=UTC`), six leases covering advance, arrears, custom steps, calendar basis, reassessments and an opening balance | 2,500 values compared, largest difference below ₹0.01 |
| GST functions against the reference JavaScript (keys, document classes, GSTIN keys, one-token rule, 17 pair scores, status) | 55 comparisons, **0 differences** (one early difference was in my test harness, not the port) |
| ROU workbook formulas | Recalculated with LibreOffice headless; values agree with the engine |
| Chat smoke through the real HTTP server, synthetic files | GSTR-1 vs 3B Excel (READY); ambiguous roles asked, then completed; GSTR-2B vs books Excel **and** Markdown in one turn (two files READY); ROU from a register (`COMPLETED_WITH_WARNINGS`, advance note); ROU from chat text asked for the reporting date and the missing rent, then completed; ROU with corrected interest plus **Word and PowerPoint** (both READY, `COMPLETED`) |
| Authorisation on the new files | Same engagement 200; other engagement 404; client 403; signed out 401 |
| New permanent tests | `tests/test_workpaper_delivery.py` (10) and `tests/test_finance_tools.py` (12: engine against reference values, corrected interest, impossible and missing inputs, the three tools through chat, resume after a question, Word + PowerPoint, two files in one turn, authorisation, missing columns). Reference values are stored in `tests/fixtures/finance_reference_golden.json` with their provenance; the tests do not need the BOTS files or Node |
| Whole suite, isolated copy (`rsync` without `.git`, `.env`, `audit_output`, `vendor`, `sample_audit_data`) | **301 tests, OK, 1 skipped** (a Tesseract-absent test, because Tesseract is installed) in 123 s |
| `python3 -m compileall audit_agent tests`; `git diff --check` | Clean |

**Not verified / limits.** The bank tool's output was compared with the BOTS workbook **by sheet list**, not by running the BOTS engine on the same data, so equivalence of *matching decisions* with the BOTS bank tool is **not** established. The GST and ROU golden values come from a reference run I made, not from a second independent source; tax-law correctness (for example whether ₹2 / ₹10 tolerances suit a given engagement) is the reference tool's rule, not checked here. Real GSTR-2B portal files other than the synthetic layout were not available. No browser check was made. Very large GST files (more than about 50,000 invoices) were not timed. Nothing here is hardened.

**Tradeoffs.** Porting a focused subset kept the code small and checkable (about 2,000 lines of Python against about 17,000 lines of reference JavaScript for the GST and ROU tools) at the cost of features listed as not integrated. Keeping the BOTS interest quirk as the default preserves agreement with the tool users already trust; the cost is a warning on every advance-rent lease until the user asks for corrected interest. A decision on which basis should be the default belongs to the engagement lead.

**Files changed or added (backend only):** `audit_agent/finance/` (new package: `gst.py`, `rou.py`, `xl.py`, `gst_workbook.py`, `rou_workbook.py`, `inputs.py`, `chat.py`), `audit_agent/web/build_info.py` (new), `audit_agent/web/server.py`, `audit_agent/agent/{engagement_assistant,task_router,orchestrator,data_tools}.py`, `audit_agent/tools/bank_reporter.py`, `tests/test_workpaper_delivery.py`, `tests/test_finance_tools.py`, `tests/fixtures/finance_reference_golden.json`. No database schema change. No new package. No hosted service. `index.html`, `.env`, evidence, databases, `audit_output/` and the BOTS files were not touched.

### C14 Bank vs Books: matching stages and workpaper sections taken from the BOTS tool (implemented 2 Dec)

#### C14.1 What was inspected, and the gap

GenesisAI's engine (`analyzer.multi_pass_reconcile`) has: unique reference (pass 1), date-window and amount (pass 2), amount only as a review candidate (pass 3), same-day exact-total groups, bank reversals named as returns, control balances and a running-balance check. The BOTS engine (`bank_engine.js`, about 140 KB, read only, run in Node for the comparison) has the same one-to-one core and in addition, in the order it runs them: fee-with-tax rounds; amounts written in a Books narration; reserving the components of a batch by party; one-to-one tiers by reference, then party, then nearest date; swap repair; cheque numbers as keys; same reference with a different amount; consolidated cheque-deposit credits agreed by total only; one bank line made of several Books entries in staged windows; consecutive-serial batch runs; several bank lines for one Books entry; part payments; deposit batches; reference or voucher groups; bank reversals and reversals on both sides; amount out by a few rupees; Books entries that cancel each other; then classification (bank charge, interest, outstanding, in transit, returned cheque).

| BOTS stage or section | GenesisAI before | Now |
|---|---|---|
| Cheque number as a key (`CLG/…/number`, `REJECT:number`, cheque field) | Not used (a six-digit number is too short for the engine's reference tokens) | **Added**: pair on cheque number and equal amount, one on each side; confirmed on the same date, review item when dates differ |
| Amounts written in a Books narration `(a+b+c)`, `a*n` | Not handled | **Added** (each component must be its own bank line; ties by nearest date) |
| One bank line, several Books entries (windows 0, 2, 7 days; 21, 45 only with party) | Same-day exact total only | **Added** (BOTS combination search: whole total first, then the nearest 18 candidates up to 7 members, cheapest wins, a tie is refused; party narrowing; "strangers" guard) |
| Several bank lines, one Books entry; part payments | Not handled | **Added** (lines within 2 days of each other, within 7 days of the entry; by party or by the kind of payment; pairs within Re 1 only with the party's own words on both lines) |
| Deposit batches (consecutive receipts adding to one unitemised credit, up to two left out) | Only through the method-of-payment field | **Added**; a credit that names a party, a return, or a "Cons Chq Dep" credit is excluded exactly as BOTS excludes them |
| Classification of open lines (bank charge or tax, interest or TDS, returned item, outstanding, in transit, outside the period) | One "Not found" label | **Added** (Reconciling items sheet) |
| Open lines proof | Balance bridge needs opening and closing balances | **Added**: line-level proof that the difference between the two totals equals open Books entries less open bank lines plus matched differences, as live formulas |
| Sheets "Read Me, Summary, Report, Report BS vs BB vs PR, Bank vs Books, Books vs Bank, Groups, Reversals, Cheque deposits, Q1–Q9, Mapped lines, Checks we ran, Verification, Files used" | Present (earlier work) | Unchanged |
| "What we corrected" | Not present | Not added: it is the BOTS tool's own log of defects found during one engagement |
| "Bank statement working" (every statement line with its keys and matching attempt), combined statement and book sheets | Not present | **Not added** |

#### C14.2 What was implemented

- **`audit_agent/tools/bank_stages.py` (new).** Runs only on lines the engine left open, so nothing the engine matched is touched (`registry` default `additional_stages=true`; `false` turns it off). Order: cheque number → narration amounts → one bank line / several Books entries → several bank lines / one Books entry → part payments → deposit batches. A line is claimed once; every group adds up to the cent (`variance 0.0`); ties are refused; a line that carries a reference that another open line also carries is not offered to a group; the BOTS name tests (`partyAgree`, `nameHeld`, `strayName`, stop words) are ported.
- **Review status is kept.** Every stage group has `confirmation_required: true`, `review_status: "REVIEW_REQUIRED"`, `review_reason` (why it needs review), `evidence` (window, party, components), `stage`, and the full source rows on both sides (lineage). A cheque-number pair on the same date is `CONFIRMED`; with different dates it is a `Date Mismatch` review item with a query. Stage groups use the existing `grouped_matches` shape, so Groups, Mapped lines, the registers, Q1–Q9 and Things to check show them without further change.
- **Existing groups that were not proved are re-examined.** Before the stages run, an engine group is released to them when it is many lines against many lines, has more than 7 lines on a side, or is one line against several with no party or reference tying them together (cheque and reversal groups are left alone). Whatever no stage proves in a smaller group goes back into the original group, which still balances because every stage group balances by itself, and keeps the engine's method name with `reduced_by_stages`. **This changes results for the chat path.** The defect, shown on synthetic data: the engine alone grouped 2 bank lines with 6 Books entries of unrelated payments into one "statement batch" (and, on a 900-case set, one group of 5 bank lines and 13 Books entries) because any set of open lines balances once its true partners are all in; the lines then could not be matched to their own partners. Regression: `test_a_many_to_many_total_that_lumps_unrelated_payments_is_re_examined` and `test_a_group_the_stages_cannot_improve_is_left_exactly_as_the_engine_made_it`.
- **`analyzer.multi_pass_reconcile(..., expose_views=False)`.** A new parameter, off by default, adds `engine_views` (open lines read the engine's own way, plus the lines of its groups). A plain call returns exactly what it returned before.
- **Chat.** When a stage produced a match, the answer ends with "Additional matching stages: N further match(es) …, each needs review" and `reconciliation.result.additional_stages` carries `{matches, by_stage, review_status, open_bank_lines, open_book_entries, proof}`. When no stage matched, the answer and the structured result are byte-for-byte what they were (the golden test).
- **Workbook (`bank_reporter.py`).** New sheets **Matching stages** (stage summary with status, then every matched line with serials, totals, difference, review status, reason and evidence) and **Reconciling items** (every open line described and linked; counts and totals by kind as formulas; the proof). The Summary has two new rows and links to both sheets. **Serials link to the right register row** in Matching stages, Reconciling items, Queries, Q1–Q9, Mapped lines and Groups (internal hyperlinks to `'Bank vs Books'!A{n+2}` or `'Books vs Bank'!A{n+2}`; a test follows every link and compares the serial at the target). Group labels use the stage name ("One book entry, several bank lines · review allocation") instead of one generic label. Read Me lists the new sheets. No schema change, no new package.

#### C14.3 Comparison with the BOTS engine (run here; synthetic data)

The BOTS engine was run in Node on the same inputs as GenesisAI and the results were compared line by line. Nothing below is a claim that the two tools agree in general.

| Check | Result |
|---|---|
| 28 small scenarios, one per behaviour (reference, date, short payment, fee with tax, batch, part payments, bulk by party, reversal, returned cheque, rounding, narration amounts, day total, deposit batches, party only, amount only, outstanding, bank-only interest, crossed references, duplicates, offsetting entries, stranger guards, cheque number) | Lines left open: **identical to BOTS in 25**; 3 differ by design of GenesisAI's own engine and are asserted as differences in `tests/test_bank_stages.py` (same-day exact-total group matches three unrelated lines where BOTS leaves them open; same-reference amount mismatch paired where BOTS leaves offsetting Books entries open; GenesisAI's own engine, not the stages, matches two entries of different parties to one bank line where BOTS refuses). Without the stages, 6 further scenarios differed: part payments, amounts in the narration, party bulk over three days, part payments of different parties, and two deposit batches |
| 300 planted payments (321 bank, 335 Books lines): references, shifted dates, party only, bulk, part, narration amounts, deposit batches | BOTS recovered all 272 planted payments (every kind); **GenesisAI alone: bulk 10/16, deposit 1/3, narration 0/5, part 0/22; with the stages: all recovered, equal to BOTS**. Links that are not a planted truth: 2 and 2 |
| 900 planted payments (977 / 1,020 lines) | Bulk 45/45, narration 24/24, part 59/59 for both; deposit 4/17 for both. Non-truth links: BOTS 5, GenesisAI with stages 9 (all around deposit-like credits: a subset-sum fit to several receipts; each is a review item) |
| 6,000 planted payments (6,486 bank / 6,999 Books lines) | Bulk BOTS 307/312, GenesisAI 304/312; narration 167/167 both; part 189/372 vs 188/372; deposit 0/190 both. Non-truth links 117 vs 131. Time: engine 15 s, stages 5 s (a first version took 25 s and ran out of its budget before one stage; fixed with day and reference indexes) |
| Line-level proof | `unexplained = 0.00` in every run above; recalculated in LibreOffice for the workbook |
| Workbook | Compared with the BOTS sheet **list** and its Read Me descriptions only. The BOTS workbook itself was not produced (it is built in the browser app), so layout, column order and styles were **not** compared cell by cell |

#### C14.4 Not supported, and limits

- BOTS stages not ported: fee-with-tax rounds and consecutive-serial batch runs (GenesisAI's same-day total group covers only the same-day case), swap repair, rounding to whole rupees, one-digit-corrected narration notes, day-group proof by party, fixed deposits booked in parts, reversal pairing across both sides, Books entries that cancel each other, "amount out by a few rupees" with party agreement, vendor and customer code patterns, own-account-number names, the reference or voucher group passes, consolidated cheque credits "agreed by total only" labelling. A cheque number does **not** upgrade a weaker match the engine already made (it only matches lines the engine left open).
- Sheets not added: "Bank statement working" and the two combined-data sheets; "What we corrected" is BOTS-specific.
- The BOTS thresholds (Rs 500 bulk minimum, Rs 10,000 deposit minimum, 18-candidate and 7-member caps, 2-day span) are fixed in `DEFAULTS` and were not tuned to any real file. No real bank statement was available; every number above is from synthetic data, so precision and recall on real ledgers are unknown. The comparison cannot show that BOTS is right where GenesisAI differs.
- Over 4,000 open lines on either side, the grouping stages are skipped and the sheet says so; a 25-second budget stops the stages cleanly.
- Not hardened; no browser check; the chat answer and workbook were checked through the real HTTP chat endpoint and the downloaded file.

**Files changed or added (backend only):** `audit_agent/tools/bank_stages.py` (new), `audit_agent/tools/analyzer.py` (`expose_views`), `audit_agent/tools/registry.py` (`additional_stages`), `audit_agent/tools/bank_reporter.py` (labels, two sheets, links, Read Me, Summary rows), `audit_agent/agent/engagement_assistant.py` (chat summary and `additional_stages` in the structured result), `tests/test_bank_stages.py` (13 tests), `tests/fixtures/bank_stage_reference.json` (scenarios and planted data with BOTS outcomes and provenance). Unchanged and still passing: `tests/test_reconciliation_golden.py`. `index.html`, `.env`, databases, evidence, `audit_output/` and the BOTS files were not touched.

**Verification run:** `tests/test_bank_stages.py` 13 tests (open lines against BOTS on 28 scenarios, each stage fires and is marked for review, BOTS refusal rules kept, cheque-number pairing, summary counts, proof, planted recovery against BOTS counts, the lumped group re-examined, an unimprovable group left exactly as the engine made it, and through the chat endpoint: the file is READY, the new sheets exist, every serial link lands on its own register row, the proof formulas are present). Whole suite in an isolated copy: **316 tests, OK, 1 skipped** (Tesseract-absent test). `compileall` and `git diff --check` clean.

### C15 Facts and tables given in chat feed the existing engines (implemented 2 Dec)

#### C15.1 What changed, in one view

A user can now give an engine its inputs in the message instead of attaching files. Nothing is calculated by the new code: it reads what was written, checks it is complete enough for the engine, asks for what is missing, and then calls the **same engines, workbook writers and artifact path as before**. Extraction is deterministic (patterns and typed parsers, no model call), so a phrasing it does not understand produces a question, never a guess.

| Engine | What is accepted from the message | Needed before the engine runs | Refused, and what the user is told |
|---|---|---|---|
| **ROU lease schedule** | Start date; end date or a term (months or years); monthly rent; IBR; advance or arrears; escalation % and interval; "corrected interest"; initial direct costs; incentives; reporting date. Also a **lease register pasted as a table** (same columns as an uploaded register) | Start, end or term, rent with its period, IBR, timing, reporting date. Every pasted lease row must be complete | A rent with no period ("rent 100000"): asked whether it is per month, quarter or year (a yearly or quarterly amount is divided by 12 or 3 **visibly**, in the answer and the assumptions). Two different values for one item in a message (IBR 9% and 10%): not chosen, asked. A later message that contradicts an earlier one: asked. A pasted row with an unreadable date, rent or IBR, or timing other than advance or arrears: the table is refused |
| **Bank vs Books** | Two pasted tables (bank book and bank statement), identified by their label line ("Bank book:") or columns, else by asking | Both sides, every row with a readable date and an amount (or debit and credit), a reference or description column, at most 300 rows each | One table only: it is kept in this session and the other is asked for. An amount with text beside it ("10 Dr": the sign cannot be read), an unreadable date or amount: the table is refused naming the row. **Two balances or totals**: explained as not being a reconciliation (the difference of the two figures is given as arithmetic on the user's numbers, labelled as such). A mix of attached files and a pasted table: asked to use one kind for both sides |
| **GSTR-1 vs GSTR-3B** | Pasted return tables (GSTIN, month, taxable value, IGST, CGST, SGST per row), **or figures written in a sentence** ("GSTR-3B for April 2025 GSTIN …: taxable value 10,00,000, IGST 0, CGST 90,000, SGST 90,000"). One return may be attached and the other pasted | GSTIN of 15 characters, a readable month, and all four values on every row, for both returns | A return given only as taxable value and a total tax, or without GSTIN or month: the missing items are named and nothing is split or assumed. The answer says this compares return summaries, not invoices |
| **GSTR-2B vs purchase register** | Two pasted invoice tables (supplier GSTIN, invoice number, invoice date, taxable value, tax heads); mixed with an attached file is allowed | Every row: invoice number, readable date, taxable value, readable tax values; supplier GSTIN of 15 characters on the GSTR-2B side | **Totals of ITC or tax**: explained as not reconcilable (invoice by invoice is the method) and the user is asked for the files or the invoice rows |
| **Dataset analysis** (the existing procedures: totals by group, top N, duplicates, anomalies, profile, comparison questions, and the Word, PowerPoint, PDF, Excel, CSV outputs) | A pasted table with a header row, at least 2 and at most 300 rows | The existing planner's own checks (it still asks which column is the measure, which is the group, and so on) | One row or too many rows: refused with the reason |

Every refusal that stops before the engine says that **no file has been created yet** (each of these tools delivers a workbook by default). Nothing is filled in: a refused table is not kept in the session, so the user attaches the file or pastes a complete table.

#### C15.2 Origin of every input

Three origins are kept and shown: `user_stated` (written in a message), `pasted_table` (rows pasted in a message) and `uploaded_evidence` (attached to the engagement).
- In the answer: a sentence such as "Inputs came from a table pasted in chat (GSTR-3B, 2 row(s)); figures you wrote in chat (GSTR-1 …)". ROU facts: "details you stated in chat (start, end or term, rent, …). Nothing else was assumed about the lease." A dataset analysis ends "Based on the table you pasted in this chat; it is not uploaded evidence and has no source file behind it."
- In the structured result (additive fields): `final.finance.inputs[]` (`{origin, source, rows | field, value}`), `final.reconciliation.result.input_origin[]`, `final.input_origin[]` for a dataset analysis.
- In the file: the Bank workbook Read Me shows "Book source: Bank book (pasted in chat)"; the GST and ROU "Source files" sheet lists "Pasted table …" or "Stated in chat (not uploaded evidence)"; the ROU and GST report assumptions repeat the origin. Artifact `lineage.evidence_ids` is empty for pasted inputs (a pasted table is not evidence in the register); for a pasted analysis `lineage.dataset_ids` names the pasted dataset.
- Pasted tables used for an analysis are stored as a dataset of `kind` **`pasted`** in the engagement's dataset store (no schema change; `evidence_id` is empty, lineage says `origin: pasted_table`, the metadata warns that it is not uploaded evidence). The existing engagement-scoped dataset routes show it; another engagement gets 404.

#### C15.3 Questions, follow-ups and the session

- What is known is kept as plain JSON in the session's pending state (`pending_plan.hints.inputs`: typed facts with origin and source, the pasted tables, notes). A question names what it already has: "So far, from your messages: starts 2025-04-01; 36 months; IBR 9%. I still need whether 100,000.00 is the rent per month, per quarter or per year; whether rent is paid in advance or in arrears."
- A reply answers a question when it supplies one of the missing items (a new table, a typed bare answer such as "9%", "per month", "in arrears", "3 years", "1 April 2025", a role answer such as "the first is the bank book", or attached files). Anything else is treated as a **new request** and the pending question is dropped, as before.
- **Same session only:** a new session never sees the earlier facts or tables (tested).
- New `clarification.field` values (all additive; the interface already treats `NEEDS_INPUT` and options generically): `lease_inputs`, `reporting_date`, `table_roles`, `attach_or_paste`, `gst_figures`, `invoice_rows`, `other_side`.
- Routing ignores pasted rows: the words of the message decide the intent, so a party named "Reconcile everything LLP" in a row cannot change it (`task_router.split_prompt` removes tables). A line of prose is a table label only if it is short or ends with a colon and does not read as an instruction.

#### C15.4 Changes to behaviour that existed before

- ROU from words: rent stated without a period used to be read as monthly with a note; it is now asked. "advance" or "arrears" on its own is now recognised (both in one message is asked). Facts are kept per item with their source instead of re-reading the concatenated text; the earlier `carried_text` mechanism is gone.
- Bank vs Books, GSTR and ROU runs for attached files are unchanged (their tests pass untouched).

#### C15.5 Not supported, and limits

- Not mixed for Bank vs Books: both sides pasted, or both attached. Mixed attached and pasted is supported for GST only.
- ROU from words does not take reassessments, custom escalation steps, opening balances for leases already running, or the calendar basis; those are not read from pasted tables either (the uploaded-register path has the same limits).
- Bank workbooks from pasted rows have no opening or closing balances unless control rows are pasted in the table (not tested), so the balance bridge may say "not available".
- A bank amount written with Dr or Cr is refused rather than interpreted. Dates are read day first (03-04-2025 is 3 April), as in the engines.
- Compound requests (several tasks in one message) with pasted data are not routed through the orchestrator; ask for one task at a time. A comparison or join of two pasted tables in the dataset procedures was not tested.
- Extraction is pattern-based: unusual wording produces a question. Rent in words ("one lakh") works only as "1 lakh"; numbers must be digits.
- Only the first 300 rows of a table are ever taken as a chat paste; a longer table is refused and should be attached.
- Not hardened; no browser check; real client layouts were not available, so all inputs below are synthetic.

#### C15.6 Checks performed (2 Dec; synthetic data)

| Check | Result |
|---|---|
| `tests/test_chat_inputs.py` (29 tests): amount, table and label parsing; the routing ignoring pasted rows; row-by-row completeness for transactions, returns, invoices and leases; stated GST figures; totals refused; lease facts with origin, rent period, yearly conversion, ambiguity, conflict, bare typed answers, JSON round trip; through the real chat endpoint: ROU over three messages, yearly rent and two IBR values, a reply that is not an answer, a new session with no memory, a pasted lease register and a refused one, pasted Bank vs Books (origin in result, Read Me, empty evidence lineage, review candidates kept), a table waiting for its counterpart, incomplete rows, totals, mixed sources, roles asked then answered, pasted GSTR-1 and 3B and figures in a sentence, GST totals refused, counterpart missing then files attached, one return attached and one pasted, pasted GSTR-2B and register with Excel and Markdown, 2B totals refused, a pasted analysis with a Word report stored as a `pasted` dataset (200 in its engagement, 404 in another), duplicates, an ambiguous measure asked and answered in the session, one-row tables refused | All pass |
| Whole suite in an isolated copy | **345 tests, OK, 1 skipped** (a Tesseract-absent test) in 138 s; includes the golden reconciliation test and the earlier finance, bank-stage and delivery tests unchanged |
| End-to-end smoke through the real HTTP chat server (scratch script) | ROU from words over three messages: READY workbook, Source files sheet says "Stated in chat (not uploaded evidence)"; pasted Bank vs Books: READY, Read Me shows both sources as pasted; pasted GSTR-1/3B and 2B/register: READY (the latter with a Markdown file); every event of every turn passed the event-contract validation |
| `python3 -m compileall`; `git diff --check` | Clean |
| **Not run** | A browser, real ledgers or returns, tables over 300 rows, other models of phrasing than those in the tests |

**Files changed or added (backend only):** `audit_agent/agent/chat_inputs.py` (new), `audit_agent/finance/chat.py` (inputs gathered per engine, origin in answers and files, questions), `audit_agent/agent/engagement_assistant.py` (pasted Bank vs Books via `_reconcile_core(sources=…)`, pasted analysis, resuming questions, attached files answering "attach the files"), `audit_agent/agent/orchestrator.py` (`resolve_reply` for input questions), `audit_agent/agent/data_tools.py` (`preloaded` datasets, origin line), `audit_agent/agent/task_router.py` (rows removed before routing), `audit_agent/data/ingest.py` (`register_pasted`), `tests/test_chat_inputs.py`. No schema change, no new package, no hosted service. The frontend (`index.html`), `.env`, evidence, databases and `audit_output/` were not touched by this work.

### C16 Universal chat orchestration: one registry of capabilities (implemented 2 Dec)

#### C16.1 The reported case and its exact cause

**Reproduced** through the real chat endpoint: "Prepare an Excel workpaper for this lease: starts 1 April 2025, 36 months, rent 100000 a month, IBR 9%, paid in advance" (with or without the response-preferences line) returned `NEEDS_INPUT`: "The selected evidence has no table I can read, so nothing was created." The same facts phrased "What is the lease liability if the lease …?" returned "Select at least one evidence file so I can inspect its contents."; "Find duplicate payments", "Select an audit sample" and "Profile the data" with nothing attached went to the general model route and, with the model stubbed, failed with `assistant_execution_failed (AssertionError)`.

**Causes, in the order the request meets them (all in the shared path, not in the lease engine):**
1. **Intent came only from fixed wording.** `task_router` recognised the lease calculation only for a verb followed by "lease schedule / liability / …". A request that stated the lease in other words matched nothing, and with an Excel file asked for it became the generic action `generate`; a question became `extract`; anything else `chat`.
2. **`generate` was a file-handling action.** It looked only at the *selected evidence*: no evidence, or evidence that is not prose, produced the "no table I can read" answer, although the message itself carried the whole calculation. (When a PDF or Word file chosen earlier in the session was still selected, the same request produced a summary of that document instead.)
3. **No single place said what a capability is.** Which wording asks for it, which facts identify it, what inputs it needs, which handler runs it, were spread across `task_router`, `finance.chat` and `engagement_assistant`, so each new case needed its own special case and a request nobody had special-cased fell through to the nearest file handler or the model.
4. **Evidence from earlier turns outranked facts in the message.** A session keeps its selected files; an engine that read "the selected tables" would read a bank file for a lease the user had just typed (`missing_columns`), or stated GST figures would be mixed with unrelated attachments.
5. **Capabilities that need a table had no input check** when none was given, so they reached the general model route.

#### C16.2 What changed (smallest correction; the engines and calculations are untouched)

- **`audit_agent/agent/capabilities.py` (new): the registry.** One `register(Capability(...))` per capability: `action`, `label`, `summary` of its inputs in words, `needs` (`tables`, `table_pair`, `facts_or_tables`, `documents`), `mode`, `intent` (the wording that asks for it), `facts` (a signature of facts or tables only it can use), `result` contract and a `handler` the owner binds. Registered: lease schedule (`rou`), GSTR-1 vs 3B, GSTR-2B vs register, bank vs books (`reconcile`), duplicates, anomalies, sampling, profiling, dataset analysis, documents. A new capability is one `register` plus one `bind`; the router, the input checks and the "what can you do" answer read the same table. The finance engines bind their own handler (`finance.chat` calls `capabilities.bind`), so the assistant no longer names them. The bank engine's own wording patterns stay in `task_router` (not moved: that would have been a broad refactor).
- **Order of authority (stated in the module and applied in `task_router.plan`):** the user's explicit wording; then facts or tables the message states; then a capability selected in the interface. Response preferences, filenames, file types and evidence selected in earlier turns never choose a capability. A mode selected in the interface is not overridden by a guess from facts, but is overridden by explicit wording.
- **Facts identify a capability when nothing was named.** A message whose words ask for work (`calculate`, `prepare`, `give`, `what`, a file format, …) and that states at least three lease facts including IBR or timing is a lease calculation; stated GSTR-1 and GSTR-3B figures, or two labelled GST or bank tables, identify theirs. Two capabilities fitting the same message produce a question ("Which one do you want?"), never a guess. A question about a document that mentions a lease or rent is not a calculation.
- **Honest answers where no capability fits.** Work with no engine (income tax or TDS computation, fixed asset register, loan EMI, payroll, trial balance or balance sheet, deferred tax, NPV or IRR) asked as a task is answered `UNSUPPORTED`: "GenesisAI has no engine for it, so I have not calculated or created anything", with the list of what exists. A file asked for with nothing to work from lists the capabilities and what each needs (instead of "no table"). Duplicates, anomalies, sampling and profiling with no table say what is missing and name a selected file that is not a table. Each says no file has been created.
- **The inputs of a turn are kept apart** (`TurnInputs`: the user's words, pasted tables, selected files, whether all are tables, the session's pending question, the preferences text). Pasted rows were already removed before routing (C15).
- **Facts and pasted tables in the message win over evidence selected earlier.** The lease engine reads an attached register only when the message does not state the lease; GSTR-1/3B and GSTR-2B ignore evidence that is not needed once the message supplies every side; pasted bank tables are no longer refused because a file chosen earlier is still selected. One GSTIN and month stated once in a message apply to both returns.
- **Extra wording** for the lease capability: "working paper for the lease", "schedule for the lease", "lease calculation".

#### C16.3 Follow-ups, evidence and failures (behaviour that was checked, mostly unchanged code)

Follow-up state is the session's pending question (C15); an answer resumes only its own session and a reply that does not answer is a new request. Evidence from another engagement is refused with 403 before any engine runs; a client sign-in gets 403. An engine exception gives an `error` event with the engine's code and "Nothing was produced"; a writer failure gives `FAILED_OUTPUT` with the file `FAILED`, no download URL and no "Files:" line; the file is announced (`create_file` tool result, `final.artifacts`) only after the engine result and after the artifact service validated the file.

#### C16.4 Checks performed (2 Dec; synthetic data)

| Check | Result |
|---|---|
| `tests/test_orchestration.py` (20 tests). Routing: 13 requests across the capabilities, each with and without a response-preferences line, give the same action; explicit wording beats a selected mode but facts alone do not; document questions that mention a lease are not calculations; pasted rows and filenames never choose; ambiguous facts are asked; the registry has every capability once and the finance engines bound. Chat: **the reported request** (four phrasings, with and without preferences: READY workbook, finance result, no "no table"); a text request after a PDF turn is not taken over by the PDF; stated lease facts win over tabular evidence selected earlier; a selected mode, a file named "reconciliation" and a preference do not override explicit duplicates, profiling or lease requests; facts and labelled tables reach ROU, GST 1 vs 3B, GST 2B and Bank vs Books without naming the engine; eight missing-input cases give a focused question, no file and no execution error; a PDF for a table task is named as not a table; the menu lists what exists and not an income tax computation; answers resume only their own session for ROU, GST, bank and analysis; attached files reach GST, other-engagement evidence gives 403, client gives 403; three unsupported requests give `UNSUPPORTED` with no file; an engine failure and a missing-column file give errors with "Nothing was produced"; a writer failure gives `FAILED_OUTPUT`; the file is announced only after the engine result | All pass |
| The reported-case test with fact inference switched off | Fails with the original "no table" answer (so it guards the cause) |
| Whole suite in an isolated copy | **365 tests, OK, 1 skipped** (a Tesseract-absent test) in 126 s; the golden reconciliation, finance, bank-stage, chat-input and delivery tests pass unchanged |
| Battery of 13 text requests through the real chat endpoint (scratch script) | Every lease phrasing reaches the lease engine (asks only the reporting date when it is missing); GST figures in a sentence run the comparison; duplicates, sampling and "an Excel workpaper" with nothing attached ask for the missing input; no unrelated error |
| `compileall`; `git diff --check` | Clean |

#### C16.5 Remaining limits

- Capabilities exist only where an engine does: lease schedule, GSTR-1 vs 3B, GSTR-2B vs register, bank vs books, duplicates, anomalies, sampling, profiling, dataset analysis, document reading. Tasks outside that list and outside the short list of known no-engine tasks (C16.2) go to the general model answer as before; that answer is not an engine result and must not be read as one.
- Vague wording without a named return ("Check my GST returns for mismatch between sales return and tax return") is not routed to a GST engine; it reaches the general answer. Name GSTR-1 and GSTR-3B, or GSTR-2B and the purchase register.
- Fact inference is deliberately conservative (three lease facts including IBR or timing; both GST returns; both labelled tables) so a document question is never taken for a calculation; a lease described with fewer facts and no wording that names it will be asked about by the general route, not calculated.
- The bank reconciliation's own wording patterns remain in `task_router`; the registry holds its metadata and fact signature only.
- Evidence selected in earlier turns is still available to a later turn that asks about evidence (that is how a session works); it is no longer read for facts the message states.
- Not hardened; no browser check; synthetic data only.

**Files changed or added (backend only):** `audit_agent/agent/capabilities.py` (new), `audit_agent/agent/task_router.py` (reads the registry, fact inference, unsupported tasks), `audit_agent/agent/engagement_assistant.py` (dispatch through the registry, honest menus, `TurnInputs`), `audit_agent/agent/chat_inputs.py` (a GSTIN and month stated once apply to both returns; mentions of a return without figures are ignored), `audit_agent/finance/chat.py` (handlers bound to the registry; message facts and pasted tables win over earlier evidence), `tests/test_orchestration.py` (new). No schema change, no new package, no frontend file (the trace showed no frontend request defect: the request body was correct).

### Observations during this work

- My early test runs were made from the project folder. `test_audit_agent.py` writes reconciliation workbooks and decks to the real `audit_output/`, so **12 generated files were added** (00:31 to 00:38 on 2 Dec). Nothing was overwritten or deleted. I left them in place.
- A running app (started 00:41 by another process) deleted one assistant session file, `audit_output/engagement_assistant/…/4f42d9f2….json` (237 KB). It is preserved in the R1 backup archive. A new `document_index.sqlite3` appeared at 00:41 from that app running the new code.
- The commit identity is still the repository's placeholder.

### Data protection record

| Step | Outcome | Tag |
|---|---|---|
| R1 | Full backup, including `.env`, in `/Users/apple/genesis-backups/2026-12-01_2200`. Restore test 25/25, 210 tests run in the restored copy. Same disk as the project, and FileVault was off | [T] |
| R2 | `audit_output/`, `.stage1-backup-*/` and `.env.*` ignored (`.env.example` excepted) | [T] |
| R3 | 130 `audit_output/` files and the 2 client-named workbooks untracked; `sample_audit_data/` ignored; all 271 local files unchanged | [T] |
| R4 | 26 paths matched the reviewed list; no secret pattern or `.env` value found; 210 tests run, 209 passed, 1 skipped | [T] |
| R5 | `665452b` stops tracking data; `4bc0461` checkpoints source, tests and documents; `main` moved to `4bc0461` | [T] |

**Still true after R5**

- Commit `e844e6f` still contains the untracked data. **Never check out, merge, reset to or revert toward it:** Git silently overwrites current files in `audit_output/` with old ones, and switching back deletes them. `git clean -fdx`, `git clean -fdX` and `git stash -a` delete data and `.env` **[T, synthetic repository]**.
- A ref under `refs/codex/turn-diffs/checkpoints/` (apparently created by Codex) points to a snapshot tree `945393d` holding 347 files, including 268 under `audit_output/` with 23 evidence files; no databases or `.env`. `git push --mirror` or `git bundle --all` would include it **[T]**.
- The checkpoint contains the client name in `BACKEND_REPORTS.md`, `FRONTEND_AUDIT_REPORT.md` and `tests/test_stage1_security.py`, and two matching balance figures in `BACKEND_REPORTS.md` **[T]**.
- Commits use the repository's placeholder Git name and email.
- The four source documents merged into this report exist only in a temporary folder.

### Decisions and approvals

| ID | Question | Recommendation | Status |
|---|---|---|---|
| D1 | Approve backup, then ignore rules, then untracking (R1–R3)? | Yes, in that order | Done |
| D2 | Approve two local commits (R5), including the four deletions? | Yes, after reviewing the file list | Done |
| D3 | Table inspection answers: keep model prose with figure checks, or render deterministically (needs two or more existing tests changed)? | Keep for 1A; this means A6 is fully met only for prose documents and partly for tables | Applied by default; A6 therefore FAILED for tables |
| D4 | Accept per-document model calls (slower, nothing dropped)? | Yes | Implemented |
| D5 | Raise assistant timeout to 90 s? | Yes | Implemented as a 90 s minimum for document answers only; saved settings are unchanged |
| D6 | Approve passwords P1–P6? | Yes | Open |
| D7 | Data already in history | Option (b) before any remote | Open |
| D8 | Are the two client-named sample workbooks real client data? | If yes, untrack them in R3 | Untracked as client data; your confirmation not recorded |

D3 is the one place the stated criteria cannot be met in full without changing existing tests. It is raised rather than lowering the bar.

### Change log

| Date | Change |
|---|---|
| 1 Dec 2026 | Read-only assessment written |
| 1 Dec 2026 | Data protection plan, Phase 1A design, event contract and interface specification written; planning findings added to the assessment |
| 1 Dec 2026 | Four separate documents merged into this report and removed |
| 1 Dec 2026 | R1 backup created and restore verified |
| 2 Dec 2026 | Repository review; R2 (run by you), R3, R4 and R5 completed |
| 2 Dec 2026 | Client names and balance figures anonymised in two reports and one test (uncommitted) |
| 2 Dec 2026 | Phase 1A backend implemented and Phase A slice 1 built: persistent extraction index, document API, format detection, comparison, location retrieval, follow-ups |
| 2 Dec 2026 | Universal chat orchestration: capability registry, intent before inputs, honest menus and unsupported replies; the "no table I can read" answer to a text lease request fixed at its cause (C16); 365 tests passed in an isolated copy (backend only, uncommitted) |
| 2 Dec 2026 | Facts and pasted tables given in chat feed ROU, Bank vs Books, GSTR-1 vs 3B, GSTR-2B vs register and dataset analysis, with origin kept and totals refused (C15); 345 tests passed in an isolated copy (backend only, uncommitted) |
| 2 Dec 2026 | Bank vs Books: six BOTS matching stages, Matching stages and Reconciling items sheets, row links, oversized engine groups re-examined; compared with the BOTS engine on synthetic data (C14); 316 tests passed in an isolated copy (backend only, uncommitted) |
| 2 Dec 2026 | Chat workpaper delivery defect root-caused and fixed (stale server, 135 s silent writer, routing, match count); GSTR-1 vs 3B, GSTR-2B vs books and ROU lease tools integrated from the BOTS references; C13 and U13 added; 301 tests passed in an isolated copy (backend only, uncommitted) |

---

## Part 1 — Current-state assessment

Assessment mode was read-only. All executed checks ran in an isolated copy of the project with temporary databases and synthetic files, except two read-only checks on the real data: schema and counts from a copy of the databases, and `.env` variable names. The local model was `qwen2.5:3b`. No hosted AI provider was contacted.

### 1. Executive summary

GenesisAI has a working platform base: sign-in, three roles, engagement isolation, an evidence register, deterministic reconciliation that produces real workbooks, and a structured document extractor that reads far more than the assistant ever uses. The full test suite passes (**210 run, 209 passed, 1 skipped**) **[T]**.

The product does not yet deliver the intended experience. Both defects you reported were traced, and the tests do not catch them.

| # | Finding | Impact | Tag |
|---|---|---|---|
| 1 | In general chat, tool results are sent as `data` but the interface reads `preview`, so the trace shows `{}` | Reported symptom, root cause confirmed | **[T]** |
| 2 | Requests exceed the 4,096-token window and Ollama silently drops content: 6,336 tokens sent, 2,050 evaluated | Model loses the question and gives a generic answer | **[T]** |
| 3 | Context selection keeps at most 8 sentences, so a one-page agreement loses 3 of 8 facts before the model sees it | Wrong "not detailed in the text" answers | **[T]** |
| 4 | With three agreements selected, the third is cut from the prompt while the result reports all three retrieved | Silent, undisclosed omission | **[T]** |
| 5 | Intent is decided by keyword patterns; "agreement" is not recognised as a document | Agreement requests take the weakest path | **[T]** |
| 6 | One-file inspection still routes to reconciliation for some wording, and always if the reconciliation tool was once selected | Reported defect only partly fixed | **[T]** |
| 7 | The engagement assistant cannot create any Excel, Word, PowerPoint or PDF file | Core promise not available in chat | **[S][T]** |
| 8 | Seeded accounts still use passwords written in source, and there is no way to change a password | Serious security gap | **[T][S]** |
| 9 | 130 files under `audit_output/`, including evidence, are committed to Git; 139 more are not ignored | Client data in version history | **[T]** |
| 10 | Almost all recent work is uncommitted on top of a single commit | Risk of loss | **[T]** |
| 11 | With the **Data analysis** response mode selected, every message routes to duplicate detection (found during planning) | Wrong procedure for any request | **[T]** |

**Recommended next step:** a narrow "reliable document answers" phase (Part 2) before any AI gateway work. A stronger model would hide findings 2–5 without fixing them, and would add external data transfer.

---

### 2. What GenesisAI currently is

A local, single-machine audit workspace **[S]**:

- A Python standard-library web server with a single-file JavaScript interface.
- A role-based platform (administrator, auditor, client) over SQLite.
- Deterministic engines for reconciliation, profiling, duplicates, anomalies, sampling and document extraction.
- A local-model assistant that works in two quite different modes (section 6).

It is not yet a general document and data assistant. Cleaning-to-workbook, mapping, multi-document comparison and report generation from chat are absent.

---

### 3. Backend architecture

**Entry points [S]:** `python3 -m audit_agent {check | auto-audit | run | chat | web}` (`audit_agent/cli.py`). `web` calls `serve_web()` in `audit_agent/web/server.py` (default `127.0.0.1:8787`, `ThreadingHTTPServer`).

| Layer | Files (lines) |
|---|---|
| HTTP and streaming | `web/server.py` (1,030), `web/platform_api.py` (2,167) |
| Assistant | `agent/engagement_assistant.py` (1,504), `agent/loop.py`, `agent/ollama_client.py`, `agent/model_runtime.py`, `agent/prompts.py` |
| Knowledge | `agent/harness2_clarity.py`, `agent/rag.py`, `agent/knowledge.py`, `agent/sessions.py`, `agent/audit_trail.py` |
| Platform | `platform/db.py`, `auth.py`, `services.py`, `procedures.py`, `catalog.py` |
| Tools | `tools/analyzer.py` (1,348), `document_intelligence.py` (994), `registry.py`, `parser.py`, `pdf_reader.py`, `document_classifier.py`, `cleaner.py`, `collector.py`, `party_reconciliation.py` |
| Outputs | `tools/bank_reporter.py` (1,420), `reporter.py`, `ppt_reporter.py` |

**Routes [S]**

| Group | Routes |
|---|---|
| Auth | `POST /api/auth/login`, `/logout`; `GET /api/auth/me` |
| Work | `/api/dashboard`, `/api/engagements[/{id}]`, `/api/tasks[/{id}]`, `/api/document-requests[/{id}]`, `/api/clarifications` |
| Evidence | `GET /api/evidence`, `POST /api/evidence/upload`, `/api/evidence/{id}`, `GET /api/evidence/{id}/preview` |
| Procedures | `POST /api/engagements/{id}/procedures/run`; `/api/reconciliation/{suggest-mapping,run,runs,runs/{id},runs/{id}/match,runs/{id}/export}` |
| Review | `/api/exceptions[...]`, `/api/exceptions/from-run`, `/api/workpapers[/{id}[/export]]` |
| Assistant | `POST /api/engagements/{id}/assistant/turn` (SSE); `GET/PATCH/DELETE .../assistant/sessions[/{id}]` |
| Client | `/api/portal/{overview,capabilities,requests,documents,messages,deliverables,activity,download,check,run,ask,upload}` |
| Admin | `/api/admin/{users,organisations,logs,health,model,model/test,capabilities,templates,methodology}`; `GET /api/model/status` |
| Legacy workspace (admin only in platform mode) | `/api/{health,chat,evidence,upload,workspace,auto-audit,reports,report,download,dataset,sessions,session,reset,trail}`, `/api/knowledge[...]` |

---

### 4. Frontend integration architecture

- `web/static/index.html`: 11,260 lines, two inline script blocks, no build step, no external resources; `node --check` passes **[T]**.
- All 33 `GET` calls in the `API` object resolve to server routes. Two returned "not found" only because no ID was supplied **[T]**. `POST` routes were not probed in this pass **[U]**.
- Chat streams Server-Sent Events: `clarity`, `status`, `tool_start`, `tool_result`, `final`, `error`.
- The token is kept in `localStorage` and also set as an `HttpOnly; SameSite=Strict` cookie **[S]**.
- `web/static/index.legacy.html` is referenced by no Python file **[S]**.
- No browser walkthrough was done in this assessment **[U]**.

---

### 5. Database and data model

SQLite, no ORM. Integrity check passes on both files **[T]**.

| Database | Tables (rows today) |
|---|---|
| `audit_output/platform.sqlite3` | organisations 2 · users 4 · auth_sessions 41 · engagements 2 · engagement_members 3 · audit_tasks 1 · document_requests 1 · clarifications 3 · evidence_items 23 · reconciliation_runs 9 · exceptions 1 · workpapers 2 · system_audit_logs 146 · org_capabilities 4 |
| `audit_output/knowledge.sqlite3` | knowledge_records 1 · knowledge_versions 3 · knowledge_usage_logs 18 · knowledge_fts (FTS5) |

Observations **[T][S]**:

- No explicit indexes, no schema version (`user_version` 0), and no migration mechanism.
- Journal mode is `delete`, not WAL, with a threaded server.
- 33 expired sessions are retained.
- Evidence originals are stored as files under `audit_output/evidence/{org}/{engagement}/`; retiring evidence keeps the file and hash.
- Extracted document content is **not persisted**. It is recomputed, with a small in-memory cache (8 documents) in `EngagementAssistantService`.
- Chat sessions are JSON files, not database rows.

---

### 6. AI and agent architecture

**One model provider:** Ollama through `OllamaClient`. There is no provider abstraction or gateway **[S]**. `ModelRuntime` holds saved/active settings and an explicit inference health test **[T]**.

**Engagement assistant path** (`prepare_turn` → `run_turn`) **[S]**

1. `_task_intent()` classifies the prompt with regular expressions.
2. Selected evidence is copied to a per-turn sandbox and extracted.
3. Tools are filtered to an allowlist for that intent.
4. One of three routes runs:

| Route | Behaviour |
|---|---|
| `reconciliation` | Deterministic, no model |
| `document_inspection` | Deterministic retrieval, then one model call with no tools |
| everything else (`general`, `duplicates`, `anomalies`, `sampling`, `profiling`) | `AuditAgent` loop: up to 12 model-chosen tool steps |

**Other model paths [S]:** client portal answers (`_portal_model_answer`, no tools, own-records context only); legacy administrator chat in `server.py`.

**Knowledge and retrieval [S]:** the TF-IDF playbook retrieval, knowledge store and lessons file are wired only into the legacy administrator workspace (`Harness2ClarityEngine`). The engagement assistant sends `rag_sources: []` and uses none of them.

**Limits in force**

| Limit | Value | Where |
|---|---|---|
| Context window | 4,096 tokens (the model supports 32,768) | `model_runtime.py:29` |
| Request timeout | 45 s | same |
| Context per file / per turn | 6,000 / 24,000 characters | `engagement_assistant.py:99-100` |
| Tool result fed back to model | 12,000 characters | `loop.py:83` |
| Inspection evidence JSON | 10,000 characters | `engagement_assistant.py:1088` |

These are character limits with no token budget. The per-turn limit alone is larger than the whole context window. The general path also carries about 7,300–7,900 characters of tool definitions.

---

### 7. Document intelligence

`read_document_intelligence()` returns a typed, versioned contract (`DocumentReadResult` v1.0): metadata, sections, tables, rows, cells, field candidates, source locations, warnings and validations **[S]**. This is already a good canonical representation.

Synthetic format results **[T]**:

| Input | Status | Result |
|---|---|---|
| XLSX, two sheets, formula | REVIEW_REQUIRED | Both sheets read |
| XLS (produced by LibreOffice) | REVIEW_REQUIRED | Both sheets read; first genuine `.xls` check |
| CSV, TSV, JSON, JSONL, TXT | REVIEW_REQUIRED | Read |
| DOCX with table | REVIEW_REQUIRED | Paragraphs and table read |
| Text PDF (1 and 9 pages) | PARTIAL | All text read |
| Scanned PDF, PNG | PARTIAL | OCR text correct; no tables |
| PPTX | UNSUPPORTED | As documented |
| XLSB | — | **[U]** no fixture or writer available |

Gaps:

- **Contract fields are barely extracted.** For the synthetic agreement the only typed field was one `amount`; no parties, dates, duration, payment terms, confidentiality or dispute clause **[T]**. `_text_field_candidates()` targets invoice-style labels **[S]**.
- **No PDF table engine** (`pdfplumber` is missing) **[T]**.
- **Reconciliation and preview use a second parser** (`parse_tabular_file`) that reads one sheet: on the two-sheet workbook it returned 30 rows and ignored the other sheet's 5 **[T]**.
- Formulas are not calculated; cached values only **[S]**.
- No extraction review or correction step, and no stored extraction **[S]**.
- Layout accuracy on real, complex documents is **[U]**.

---

### 8. Deterministic tools

| Capability | Entry | State |
|---|---|---|
| Multi-pass reconciliation | `analyzer.multi_pass_reconcile` | Works on a known-answer set **[T]** |
| Custom / simple reconciliation | `custom_reconcile`, `reconcile_datasets` | Tests pass **[T]** |
| Profile, duplicates, anomalies, sampling, extraction | `DeterministicProcedureRunner` | Tests pass **[T]** |
| Cleaning | `cleaner.clean_dataset` | Available to agent; no cleaned-workbook export from chat **[S]** |
| Vendor / purchase analysis | `party_reconciliation.py` | Present, used by reconciliation **[S]**; accuracy **[U]** |
| Restricted Python | `registry._run_python_analysis` | Legacy workspace only; no time or memory limit **[S][R]** |
| Excel / PDF / PPTX output | `reporter.py`, `bank_reporter.py`, `ppt_reporter.py` | See below |
| Word output | — | Missing **[S]** |

**Known-answer reconciliation [T]** (13 rows each side: 10 exact, 1 date shift, 1 amount difference, 1 unmatched per side): 12 matched by reference of which 10 exact, 1 amount mismatch, 1 date mismatch, 1 unmatched per side, signed variance 61.00 as expected. The Excel file (30 sheets, 124 formula cells) and 5-slide PowerPoint download and open. LibreOffice recalculation produced no formula error cells. Visual formatting quality was not reviewed **[U]**; 30 sheets for 26 rows is likely too much for a reader.

---

### 9. API and provider inventory

**`.env` [T]:** present at the project root, mode `600`, ignored by Git (`.gitignore:6`), untracked, modified today at 20:52.

| Variable name | State |
|---|---|
| `GEMINI_API_KEY` | set |
| `GROQ_API_KEY` | set |
| `OPENROUTER_API_KEY` | set |

Values were never read into output or printed. Validity of the keys is **[U]** (no provider was contacted).

**Handling note:** my first isolated copy of the project included `.env` in the session's temporary folder. I deleted that copy during this assessment, before the test-suite copy was made, which excluded it. Nothing in the application loads the file, and nothing was sent externally.

| Item | State | Tag |
|---|---|---|
| Code that loads `.env` | None, and `python-dotenv` is not installed | **[S][T]** |
| Code that reads those three names | None | **[S]** |
| Provider SDKs (`google-genai`, `groq`, `openai`, `anthropic`, `litellm`) | None installed | **[T]** |
| Gateway or provider interface | None | **[S]** |
| Environment variables the app reads | `OLLAMA_HOST` only | **[S]** |
| `.env.example` for GenesisAI | Missing (the one in `vendor/harness2/` belongs to that library) | **[T]** |
| Anthropic key | Not present in `.env` | **[T]** |

**Nothing uses your keys today.**

---

### 10. Dependencies

**Machine [T]:** Apple M1, 8 GB RAM, 75 GB free, macOS 26.5.1. The server's Python is `/usr/bin/python3` **3.9.6**. Homebrew 3.11.17 and 3.12.14 are also installed. Node 22.23.5. Ollama 0.40.19 with only `qwen2.5:3b` (3.1B, Q4_K_M).

| Package | State | Used by | Needed? | Licence cost |
|---|---|---|---|---|
| openpyxl 3.1.5 | installed (3.9 user site) | parsers, reporters | Yes | free |
| pyxlsb 1.0.10 | installed | XLSB | Yes for XLSB | free |
| xlrd 2.0.2 | installed | XLS | Yes for XLS | free |
| python-pptx 1.0.2 | installed | PPTX output | Yes | free |
| Pillow 11.3.0 | installed | images, tests | Yes | free |
| pdfplumber | **missing** | `pdf_reader.py` | Recommended for PDF tables | free |
| pypdf | **missing** | fallback reader | Optional; `pdftotext` covers text | free |
| python-docx | **missing** | not imported | Only if Word output is built with it | free |
| pandas | **missing** | not imported | No; listed in `requirements.txt` | free |
| rich, pytest | **missing** | not imported | No; tests use `unittest` | free |

`requirements.txt` therefore does not match reality: it lists unused packages and omits `pyxlsb`, `xlrd` and `Pillow` **[T]**.

**Python compatibility [T]:** on 3.11 and 3.12 the suite stops at 177 run with 35 errors because those interpreters have none of the packages. Compatibility beyond 3.9 is **unverified**, not disproved.

---

### 11. Tesseract and Poppler

| Tool | State | Detail |
|---|---|---|
| Tesseract | installed **[T]** | 5.5.5; languages `eng`, `osd` only |
| Poppler | installed **[T]** | 26.08.0; `pdftotext`, `pdftoppm`, `pdfinfo`, `pdftocairo` |
| LibreOffice | installed **[T]** | `soffice`; not used by the app |

No installation is needed. Non-English OCR would need more language data. These are Homebrew paths, so another machine or a Linux host needs its own installation.

---

### 12. Test suite and results

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

Run in an isolated copy, Python 3.9.6, with `.env` and `audit_output/` excluded **[T]**: **210 run, 209 passed, 0 failed, 1 skipped** (the Tesseract-absent path), 93 s.

| File | Tests |
|---|---|
| `test_platform_api` | 49 |
| `test_ollama_runtime_status` | 42 |
| `test_stage1_security` | 40 |
| `test_document_intelligence` | 23 |
| `test_stage1_2_procedures` | 19 |
| `test_document_intelligence_pipeline` | 16 |
| `test_audit_agent` | 14 |
| `test_platform_phase2` / `phase3` | 4 / 3 |

What the suite does not cover: answer correctness from the real model, context-window size, the field the interface reads from tool results, multi-file truncation, or any browser flow.

Note: `test_audit_agent.py:139` points a tool registry at the project's real `audit_output/` **[S]**, and isolated runs produced new workpapers there **[T]**. Run the suite in a copy to avoid adding files to real output.

---

### 13–15. Implementation status

| Component | Implemented | Partially implemented | Missing | Verification |
|---|---|---|---|---|
| Sign-in, roles, engagement isolation | ✔ | | | [T] tests |
| Password change / reset, login throttling | | | ✔ | [S][T] |
| Evidence register, hashing, retire | ✔ | | | [T] tests |
| Upload formats | ✔ | | PPTX input | [T] |
| Structured extraction | | ✔ contract fields, PDF tables, XLSB unproven | | [T] |
| Persisted extraction and review | | | ✔ | [S] |
| Retrieval and context building | | ✔ lossy, no token budget | | [T] |
| Intent understanding and planning | | ✔ keyword rules; no plan or approval step | | [T] |
| Single-document question answering | | ✔ | | [T] real model |
| Multi-document answering and comparison | | ✔ silent truncation | cross-document joins | [T] |
| Follow-up conversation | | ✔ one-page follow-up kept the fact in context | long documents [U] | [T] |
| Reconciliation and workpaper | ✔ | | | [T] |
| Other deterministic procedures | ✔ | results not persisted [R] | | [T] tests |
| Cleaning to Excel from chat | | | ✔ | [S][T] |
| Invoice–ledger mapping | | ✔ engines only [U] | guided workflow | [S] |
| Variance, depreciation, financial statement analysis | | | ✔ | [S] |
| Output generation | | ✔ reconciliation and workpaper exports | Word; any export from engagement chat | [S][T] |
| Knowledge and RAG | | ✔ legacy workspace only | engagement chat use | [S] |
| Exceptions, workpaper lifecycle | ✔ | | | [T] tests |
| Client portal | ✔ | | | [T] tests |
| Administration, model status | ✔ | | | [T] |
| AI gateway, hosted providers, usage tracking | | | ✔ | [S] |
| Audit logging | | ✔ append-only by convention | tamper evidence | [S] |

---

### 16. Known defects and root causes

#### 16.1 Tool output shows `{}` — confirmed

`AuditAgent.run_turn()` emits `tool_result` as `{step, ok, tool, result_hash, data}` (`loop.py:78`). The scoped path forwards it unchanged. The chat renders `{arguments: pl.arguments, result: pl.preview}` (`index.html:9387`, `10037`). Neither field exists, so `JSON.stringify` yields `{}`.

**[T]** A scripted-model turn produced keys `data, ok, result_hash, step, tool`, and the same JavaScript expression printed `{}`. The legacy route sends `preview` (`server.py:228`) and so does inspection mode (`engagement_assistant.py:1043`), which explains why behaviour differed between documents. Replayed sessions use `ev.preview` too (`index.html:9103`, `9143`) **[S]**.

#### 16.2 Agreement facts do not reach the answer — confirmed, four causes

Synthetic agreement containing 8 facts; extraction found all 8 in the source text every time.

| Stage | 1 page | 9 pages |
|---|---|---|
| Extracted source text | 8/8 | 8/8 |
| Context sent in auto mode | **5/8** | **6/8** |
| Content retrieved in extraction mode | 8/8 | **5/8** |
| Real model answer, auto mode | **5/8** | **3/8** |
| Real model answer, extraction mode | 8/8 | **5/8** |

Real-model results are from one run each; wording and tool choice vary between runs.

1. **Eight-chunk cap** — `_select_text_excerpt()` stops at 8 sentences (`engagement_assistant.py:355`), ranked by word overlap with the prompt. On one page this drops payment terms, confidentiality and dispute resolution, exactly the facts the model then called "not explicitly detailed" **[T]**.
2. **Context overflow** — after `read_pdf`, the follow-up request is 6,336 tokens but 2,050 are evaluated at `num_ctx` 4,096 **[T]**. With an equivalent constructed request, 4,096 gave a generic reply that ignored the question, while 32,768 (5,853 tokens) gave a correctly structured summary naming both parties.
3. **Raw tool payload** — `read_pdf` returned 60,034 characters; only the first 12,000 are passed on, beginning with engine and page metadata, and containing 5 of 8 facts **[T]**.
4. **Routing** — "Summarise this agreement…" and "Identify the parties… in this agreement" classify as `general`, because `agreement` is absent from `document_anchor` (`engagement_assistant.py:967`) **[T]**. "Summarise this **sample** agreement" becomes audit sampling, and "Is there a **duplicate** clause" becomes duplicate-payment detection **[T]**.

Whether your original run hit exactly these causes cannot be proven without its prompt and session; they reproduce both symptoms.

#### 16.3 Spreadsheet inspection routed to reconciliation — partly fixed

"Inspect this bank statement" now works **[T]**. These still return "Please select exactly two tabular evidence files" with one file **[T]**:

- "Review the bank and book columns in this file"
- "Does this sheet show bank vs book differences?"
- "Inspect this bank statement" when the selected capability is reconciliation

The capability is saved as a preference and restored later (`index.html:8472`, `Chat.setPref('capability', …)`) **[S]**, and an explicit mode overrides the wording. Conversely "Reconcile them" and "Please reconcile." are **not** recognised **[T]**.

Root cause: task, document type and file count are inferred together from phrases such as "bank and book".

#### 16.4 Inconsistent propagation — confirmed

- Two event shapes for the same event (16.1).
- Two parsers with different coverage (section 7).
- Three agreements: prompt cut at 10,000 characters, third file absent, yet `retrieved_evidence_ids` lists 3 and `retrieval_partial` is false **[T]**.
- `retrieval_partial` reflects only failed retrievals, not truncation **[S]**.

#### 16.5 Other defects

- **Data analysis response mode** (found during planning): its preference text is appended to the prompt before routing, so "Hello", "Summarise this agreement" and "Inspect this bank statement" all become duplicate detection **[T]**. Workaround until fixed: use another response mode.
- Scoped reconciliation sends `data` without `preview`, which the procedure screen reads (found during planning) **[S]**.
- "Clean this statement and prepare a proper Excel workbook" runs inspection only, with no tools offered and no file produced **[T]**.
- The engagement assistant's allowlist contains no report generator **[T]**, and reconciliation from chat forces `export_excel=False` **[S]**.
- `server.py:1024` tells the user to change passwords in Administration; no such function exists **[S]**.

---

### 17. Security and privacy

| Severity | Observation | Tag |
|---|---|---|
| High | All 4 active seeded accounts still use the passwords written in `platform/auth.py`. No password change or reset route exists. Workaround: create new accounts, then disable the seeded ones | [T][S] |
| High | `audit_output/` is not ignored. 130 files are tracked, including 9 under `evidence/`; 139 further files, including evidence and assistant sessions, would be added by `git add -A`. No remote is configured, so Git has nowhere to push them now | [T] |
| Medium | 25 consecutive wrong passwords: no delay or lockout | [T] |
| Medium | A foreign `Host` header is accepted. Combined with default passwords this leaves a DNS-rebinding risk (not demonstrated) | [T] / Rec |
| Medium | Request bodies are read in full, with no size limit, before authentication (`server.py:342`) | [S] |
| Medium | An administrator can point the legacy workspace at any directory; the tool path resolver then accepts a `.env` file there. Tested with a fake file; whether contents reach a model was not tested | [T] |
| Medium | An auditor with access can change an engagement's organisation through `_update_engagement`, and add any user ID as a member (found during planning) | [S], not tested |
| Low | No Content-Security-Policy, frame, content-type or referrer headers | [T] |
| Low | Token also kept in `localStorage`; no TLS if `--host` is changed from loopback | [S] |
| Low | Evidence, databases and chat sessions are stored unencrypted; expired sessions are not purged | [S][T] |
| Info | Audit trail is append-only by convention, not tamper-evident | [S] |

**Positive [S][T]:** salted PBKDF2 hashes, hashed session tokens, engagement and organisation checks, per-turn evidence sandbox, evidence labelled untrusted to the model, client assistant with no tools, saved model address restricted to loopback.

**Before any hosted provider [Rec]:** local by default; explicit opt-in per engagement; send only the needed excerpts; log provider, model and evidence IDs; never send client evidence to a free tier until you have read its data-use and retention terms. I did not review any provider's current terms **[U]**.

---

### 18. Architectural weaknesses

1. No token budget: character slices at four separate points, each able to cut silently.
2. No contract for events or tool results; producers and the interface disagree.
3. Intent is regular expressions over one prompt, with no stored task state.
4. Extraction is not persisted, so there is nothing to search, review, correct or cite later.
5. Two parsing stacks and two assistant stacks (legacy and engagement-scoped) with different abilities.
6. Chat cannot invoke the established procedure and reporting services, except reconciliation, which has its own route inside the assistant.
7. Very large files (`platform_api.py`, `engagement_assistant.py`, `index.html`) make concurrent work by several agents risky.
8. One commit in history; core modules are untracked.
9. Tests check components and mocked paths, not answers.

---

### 19. Recommended architecture and roadmap

#### Architecture [Rec] — extend what exists

| Concern | Proposal |
|---|---|
| Canonical document | Keep `DocumentReadResult` v1.0. Persist it per evidence ID and hash in SQLite. Add contract/clause field types. No second model |
| Extraction review | Per field: value, source location, confidence, status (`extracted`, `confirmed`, `corrected`). Store corrections separately; never overwrite source values |
| Retrieval | Split into page/section/table chunks, index with SQLite FTS5 (already used), retrieve per requested item rather than per prompt, and give each selected file a share of the budget |
| Context | One budget builder that counts approximate tokens, reserves room for the answer, and **reports** what it left out. Trial `num_ctx` 8,192 on the 8 GB machine and measure memory and latency before adopting it |
| Intent and planning | A typed plan `{action, targets, required_inputs, outputs}`. Action is separate from document type. Model proposes; code validates file count and permissions; ambiguous cases ask |
| Execution | One interface over `DeterministicProcedureRunner`, the reconciliation service and reporters, used by both chat and screens |
| Verification and lineage | Every answer item carries evidence ID and location; a check that quoted values appear in the source; missing items stated |
| Events | One versioned event schema with a contract test shared with the interface |
| AI gateway | A small provider interface around the existing `OllamaClient` and `ModelRuntime`: capability map, health, timeouts, rate limits, fallback, usage log, privacy policy. Standard-library HTTP, so no new paid or heavy dependency. A minimal `.env` loader and a `.env.example` with names only |

#### Roadmap

| Step | Content | Depends on |
|---|---|---|
| 0 | Protect the work: ignore `audit_output/`, commit with your approval, change seeded accounts | your decision |
| 1 | Reliable document answers (Part 2) | 0 |
| 2 | Persisted extraction, chunk retrieval, contract fields, typed planning | 1 |
| 3 | AI gateway with opt-in hosted providers | 1, 2 and privacy rules |
| 4 | Chat-driven procedures and outputs, including cleaned workbooks | 2 |
| 5 | Audit and finance intelligence (mapping, variance, depreciation) | 4 |
| 6 | Acceptance testing on unfamiliar real files | runs alongside every step |

This keeps your phases, with one change: the gateway stays after pipeline repair, so model quality is not used to mask lost context. Removing tracked data from Git history is a separate, destructive step that needs its own approval.

---

### 20. Proposed first implementation phase

Superseded by the implementation plan in **Part 2**, which carries every acceptance criterion forward (gate A1–A9).

---

## Part 2 — Data protection and Phase 1A implementation plan

### 0. What planning added to the assessment

| Finding | Effect on the plan | Tag |
|---|---|---|
| With the **Data analysis** response mode selected, "Hello", "Summarise this agreement" and "Inspect this bank statement" all route to duplicate detection, because preference text is appended to the prompt | New, serious. Fixed in change 6 | [T] |
| Today's router passes **21 of 43** proposed prompts | Baseline for change 4 | [T] |
| Ollama 0.40.19 accepts `truncate: false` and returns HTTP 400 with the exact token count instead of silently cutting | Makes the context criterion enforceable | [T] |
| No tokenizer endpoint; characters per token ranges from 1.0 (digits) to 5.6 (English) | Character limits cannot work | [T] |
| Window 8,192 instead of 4,096: model memory 2.16 → 2.32 GB, similar speed per token | Optional later | [T], one run each |
| Prototype retrieval put 8/8 facts in context using about 790 characters, on 1 page, 9 pages and a reworded document | Criterion looks achievable | [T], synthetic |
| Prototype structured answer scored 7/8 in 9 of 9 runs, 20–25 s each | Design basis for change 7 | [T] |
| `test_stage1_security.py` fixes the current inspection behaviour (model free text, prompt contents, `preview.error` as text) | Constrains the design | [T][S] |
| Scoped reconciliation also sends `data` without `preview`; the procedure screen reads `preview.data` | Same fix covers it | [S] |
| An auditor can change an engagement's organisation through `_update_engagement`, and add any user as member | New security item, separate approval | [S], not tested |

Prototype limits: synthetic documents, a word list written by someone who had seen the first one, and a "reworded" document written by the same person. Treat the numbers as feasibility, not accuracy. One alternative prompt produced invalid JSON, and one call per item did worse (6/8 and 3/8) in crude form.

---

### Workstream 1 — Repository and data protection

#### 1.1 State before remediation

Recorded before R2–R5; the current outcome is in Part 0.

| Item | Fact | Tag |
|---|---|---|
| Tracked under `audit_output/` | 130 files, including 9 evidence files and generated workpapers | [T] |
| Untracked, not ignored | 139 files under `audit_output/`; `.stage1-backup-20261201/` | [T] |
| Pending deletions | 2 root reports, 2 conversation files (all recoverable from HEAD) | [T] |
| `sample_audit_data/` | 2 tracked workbooks named as a client's bank book and statement | [T] names only |
| Uncommitted | 14 modified plus new core modules, on a single commit; no remote | [T] |
| Secrets | Pattern scan of 185 tracked and 159 untracked files: no matches; no history blob contains a current `.env` value (`vendor/` excluded from file scan) | [T] |
| Vendor | 3 nested repositories recorded as gitlinks, no `.gitmodules`, so a clone would get empty folders | [T] |
| Evidence paths | All 23 evidence rows store **absolute** paths under `audit_output/` | [T] |
| Tests | `test_audit_agent.py:139` writes into the real `audit_output/` | [S] |

`audit_output/` is live data (databases and evidence). **Nothing in this plan deletes it.**

#### 1.2 Safe sequence

This is the plan as proposed. R1–R5 have since been run; Part 0 records what actually happened, including that the backup kept `.env` and `main` was moved.

| Step | Operation | Changes | Approval | Verify |
|---|---|---|---|---|
| R0 | Stop the server and other agents; confirm nobody is editing | nothing | you do this | no process on port 8787 |
| R1 | Full backup outside the project | new folder only | **Approval** | checksums match; test restore opens both databases |
| R2 | Add ignore rules | `.gitignore` | **Approval** | untracked data leaves `git status`; files still on disk |
| R3 | Stop tracking data, keep files | Git index | **Approval** | file count and checksums under `audit_output/` unchanged |
| R4 | Review staged list, rescan secrets, run tests in a copy | nothing | none | no data file staged; suite result recorded |
| R5 | Commit A: untrack data. Commit B: checkpoint source, tests, documents | history | **Approval for each** | `git show --stat` reviewed first |
| R6 | Decide what to do about data already in history | possibly new repository | **Separate approval** | before any remote is added |

**R1 backup.** Choose a location that is not cloud-synchronised. On macOS, `~/Documents` may be synced by iCloud; check first **[U]**. `.env` is excluded; keep your keys separately.

```bash
umask 077 && mkdir -p "$HOME/genesis-backups/2026-12-01" && cd "$HOME/Documents" && tar --exclude='audit-agent/.env' -czf "$HOME/genesis-backups/2026-12-01/audit-agent.tar.gz" audit-agent
```

Take database copies with SQLite's own backup, which is consistent even if a process is writing:

```bash
sqlite3 "$HOME/Documents/audit-agent/audit_output/platform.sqlite3" ".backup '$HOME/genesis-backups/2026-12-01/platform.sqlite3'"
```

A restore must go to the same absolute path, or evidence paths break.

**R2 rules to add**

```text
audit_output/
.stage1-backup-*/
.env.*
!.env.example
```

**R3**

```bash
git rm -r --cached --quiet audit_output
```

`--cached` removes files from Git's index only.

> **Warning after Commit A.** Do not check out, merge into, or switch to any commit that still tracks `audit_output/` (including the current `main`/`e844e6f` state) and then come back. Git can then **remove those files from your working folder**. Keep the R1 backup, and ask before any branch operation.

**R5 notes.** Confirm whether the four pending deletions are intended. Decide whether the two client-named workbooks stay tracked. Commit B cannot easily be split by author, because several agents changed the same files; a single clearly labelled checkpoint is the honest option **[J]**.

**R6 options.** (a) Keep this repository local forever; (b) publish a **new** repository containing only clean files, leaving history untouched (recommended **[J]**); (c) rewrite history, which is destructive and needs its own plan.

#### 1.3 Passwords

**Current [S]:** `seed_default_users_and_orgs()` (`platform/auth.py:50`) runs only on an empty database and uses fixed passwords. All 4 live accounts still use them **[T]**. There is no change or reset route. `server.py:1024` wrongly says to change them in Administration. No login throttling **[T]**.

**Interim, no code (your action, writes to the database):** in Administration create a new administrator, sign in as it, and disable the four seeded accounts. Caveat: a new *auditor* needs engagement membership, and I found no screen for assigning it; administrators already see all engagements.

| ID | Change | Files and functions | Contract | Tests to add | Risk | Accept when | Size |
|---|---|---|---|---|---|---|---|
| P1 | Change own password | `platform_api._post`; `auth.py`; `db.py` (update hash, delete user sessions) | `POST /api/auth/password {current_password,new_password}` → `{ok}`; 400 policy, 401 wrong current | wrong current; weak; seeded value refused; other sessions revoked; no secret in logs | locking yourself out | old fails, new works, other sessions end | M |
| P2 | Administrator reset | `platform_api._admin_post` | `POST /api/admin/users/{id}/password {new_password}` | non-admin 403; sessions revoked; audit entry | admin misuse is logged only | as P1 | S |
| P3 | Offline recovery | `cli.py` new `set-password --email` using `getpass` | terminal only | mocked prompt | wrong `--output` folder | you can recover without sign-in | S |
| P4 | Random seed on new installs | `serve_web()` asks for random passwords, printed once; library default unchanged so **existing tests stay untouched** | none | CLI path random; test path unchanged | two seeding modes | a fresh server has no known password | S |
| P5 | Default-password warning | `auth.login` adds `password_is_default` | field on login and `/me` | true then false after change | extra hash on login | flag accurate | S |
| P6 | Login throttling | `auth.login` (in memory, per email) | 429 with `retry_after_seconds` after 5 failures | threshold, reset, other users unaffected | someone can lock a known email briefly | brute force slowed | S |

Policy proposal **[J]:** at least 10 characters, not a seeded value, different from the current one. No existing database record is changed by shipping this code; **you** change the passwords. No schema change is needed.

**Flagged, not planned here (separate approval):** engagement organisation reassignment and member validation; `Host` header check; request size limit before authentication; legacy workspace able to point at any folder.

---

### Workstream 2 — Phase 1A: reliable document answers

#### 2.0 Design in one view

```text
prompt ─► strip preferences ─► router: action + items (document type is separate)
evidence ─► existing extractor (cached) ─► passages with locations
passages ─► per-item retrieval ─► token budget per document ─► guarded model call (truncate:false)
model JSON ─► backend verifies quotes and assigns sources ─► answer + coverage + missing items
events ─► one contract, live and replayed
```

**Unchanged:** `analyzer.py`, `party_reconciliation.py`, all reporters, `DeterministicProcedureRunner`, authorisation, evidence staging, the extractor contract, and every existing test file.

**New modules:** `agent/events.py`, `agent/task_router.py`, `agent/context_budget.py`, `agent/retrieval.py`, `agent/answering.py`. This keeps edits to the 1,500-line `engagement_assistant.py` small.

**Two answer paths.** Prose documents (PDF, DOCX, TXT, images) use verified items. Table-structure inspection keeps today's path, because existing tests require it, and gains figure checks and coverage.

---

#### Change 1 — One `tool_result` contract (requirement 1)

| | |
|---|---|
| **Existing** | `loop.py` `AuditAgent.run_turn` (notify at line 78); `engagement_assistant.py` `run_turn`/`on_agent_event`, `_run_document_inspection`, `_run_deterministic_bank_reconciliation`, `get_session`; `server.py` `_record_tool`, `emit_scoped` |
| **Current** | General and reconciliation routes send `data` with no `preview`; general also omits `arguments`. The interface reads both, so shows `{}` [T] |
| **Proposed** | All emitters use `events.tool_result()`. Add `schema_version`, `turn_id`, `seq`, `call_id`. `get_session` normalises old events at read time |
| **Contract** | Part 3: C2–C3.4 and C5 |
| **Files** | new `agent/events.py`; `loop.py`; `engagement_assistant.py`; `server.py` |
| **Tests** | `test_event_contract.py`: every route, success and failure; old stored session replay; legacy stream; empty tool data; one terminal event |
| **Risks** | Larger session files; keeping the deprecated `data` copy doubles payload for large results; a consumer relying on a missing `preview` |
| **Accept** | No path emits a `tool_result` without `arguments` and a non-empty `preview`; running the interface expression on every sample never yields `{}`, live or replayed |
| **Size** | M. **Fixes the visible `{}` with no interface change** |

#### Change 2 — Token-aware context budget (requirement 2)

| | |
|---|---|
| **Existing** | `ollama_client.py` `chat`; limits at `engagement_assistant.py:99-100`, `:355`, `:1088`, `loop.py:83`, `server.py` tool message, `_portal_model_answer` 6,000 |
| **Current** | Character slices; Ollama silently drops excess: 6,336 tokens sent, 2,050 evaluated [T] |
| **Proposed** | (a) `estimate_tokens` = (digits×1.1 + non-ASCII×1.3 + other÷3) × 1.15. (b) Budget = window − reserved output (700) − system − tool schemas − recent history − 5% margin. (c) Whole passages are added until full; the rest are **listed**. (d) Every request sends `truncate: false`. (e) On the 400 response, read the real count, shrink once, retry; then `context_exceeded`. (f) After each call require evaluated prompt + output ≤ window; report `done_reason = length` as `answer_cut_short`. (g) Tool results are summarised to valid JSON within budget, never sliced |
| **Contract** | `final.context`; error `context_exceeded` |
| **Files** | new `agent/context_budget.py`; `ollama_client.py`; `loop.py`; `engagement_assistant.py`; `server.py`; `platform_api._portal_model_answer` (call site only) |
| **Tests** | Estimator ≥ recorded real counts for prose, JSON rows, digits, Indian amounts, Devanagari; stub 400 → one retry → error; payload always carries `truncate:false`; history trimming reported; opt-in real test with an oversize request |
| **Risks** | Requests that "worked" by silent cutting now error, including legacy chat, so budgeting must ship **with** the guard. Estimator over-counts English about 2×, wasting space. The flag is verified only on 0.40.19; older versions may ignore it, so keep the post-call check and record the minimum version. `MAX_EVIDENCE_CONTEXT_CHARS` stays as an outer ceiling because an existing test asserts it |
| **Accept** | Across all acceptance runs: zero requests with prompt or prompt+output above the window; every omission listed |
| **Size** | L |

Keep `num_ctx` at 4,096 for Phase 1A. Retrieval needs far less. Raising it is a later settings decision. Prototype answers took 20–25 s against a 45 s timeout; propose 90 s for assistant answers (**approval**: settings default).

#### Change 3 — Every selected document represented (requirement 3)

| | |
|---|---|
| **Existing** | `_stage_evidence`, `_run_document_inspection` |
| **Current** | One JSON blob cut at 10,000 characters; third agreement vanishes while reported retrieved [T] |
| **Proposed** | One model call **per prose document**, then a deterministic merge (a table for several files). Up to 8 documents per turn; the rest are `omitted: turn_document_limit` and named. Table-structure path: give each file an equal token share, never cutting JSON. A failed file does not stop the others. Progress sent as `status` |
| **Contract** | `final.coverage`; invariant "each selected ID exactly once"; `PARTIAL` |
| **Files** | `agent/answering.py`, `engagement_assistant.py` |
| **Tests** | 3 long agreements: all three answered; 10 files: 8 answered, 2 named; one unreadable; one model failure; coverage invariant property test |
| **Risks** | Latency grows linearly (about 20–25 s per file, so ~75 s for three); needs a working Stop button; session lock held longer |
| **Accept** | Three selected files all represented or each omission named with a reason; never `COMPLETED` with an omission |
| **Size** | M |

#### Change 4 — Agreement and contract routing (requirement 4)

| | |
|---|---|
| **Existing** | `_task_intent` (`engagement_assistant.py:948`), `_tools_for_intent`, `_is_explicit_bank_reconciliation` |
| **Current** | Keyword lists; `agreement` not an anchor; "sample agreement" → sampling; 21/43 prompts pass [T] |
| **Proposed** | `task_router.plan(prompt, capability, evidence)` in this order: **1** negated procedure (negation within the same clause) → never that procedure; **2** reading or question form (inspect, check, analyse, review, summarise, what, who, when, does, has, list, extract, identify) with no imperative procedure verb → document inspection when evidence is attached; **3** imperative procedure with its object ("reconcile…", "match … against ledger", "find duplicate payments/entries", "select a sample", "run Benford", "profile the data") → procedure; **4** bare command ("go ahead") → selected capability; **5** otherwise general. Words such as *sample*, *duplicate*, *anomaly*, *bank and book* used descriptively never start a procedure. Items requested are extracted from the wording |
| **Contract** | `clarity.plan`; `task_mode` values unchanged |
| **Files** | new `agent/task_router.py`; `engagement_assistant.py` delegates (existing method names kept) |
| **Tests** | `test_task_router.py` with the 43 prompts in Appendix A, each also with all 12 style/mode preference suffixes; existing routing tests unchanged |
| **Risks** | Rules still miss unseen phrasing; a genuine procedure request phrased as a question ("can you reconcile these?") must stay a procedure — include in tests; non-English prompts [U] |
| **Accept** | 43/43; every preference combination gives the same result; reconciliation never starts without an affirmative request or a bare command under that capability |
| **Size** | M |

#### Change 5 — Intent separate from document type (requirement 5)

| | |
|---|---|
| **Existing** | `_task_intent` mixes document nouns with actions; `classify_document` in `document_classifier.py` |
| **Current** | The words used for a file decide the action |
| **Proposed** | Router returns `action` only from the request. Document type comes from extraction metadata and only chooses the item word list and defaults ("summarise" on a contract → parties, dates, term, fee, payment, confidentiality, termination, dispute). Low classification confidence → generic items, stated |
| **Contract** | `clarity.plan.action`; `evidence_references[].document_type` unchanged |
| **Files** | `task_router.py`, `retrieval.py`; classifier unchanged |
| **Tests** | Same prompt over bank statement, agreement, invoice, unknown: identical action |
| **Risks** | Misclassification picks weaker items; always add terms from the prompt itself |
| **Accept** | Changing only the document never changes the action |
| **Size** | S |

#### Change 6 — No sticky override (requirement 6)

| | |
|---|---|
| **Existing** | `_task_intent` `task_mode` branch; UI `activeCapability` saved (`index.html:8472`), `preamble()` appended to the prompt |
| **Current** | Saved reconciliation capability turns "Inspect…" into a two-file error; "Data analysis" mode turns every message into duplicate detection [T] |
| **Proposed** | Server strips preference and capability text before routing. A clear read request beats the capability, reported in `clarity.capability`. Interface later sends `preferences` separately and resets the capability after sending |
| **Contract** | Part 3: C3.1 and C4 |
| **Files** | `task_router.py`, `engagement_assistant.prepare_turn`, `server.py` (pass `preferences`) |
| **Tests** | Each capability × inspect/question prompts; each preference suffix; negation tests unchanged |
| **Risks** | A user who wants the capability to win must phrase an action; the override notice explains it. Stripping must not remove user text containing similar brackets: match only the exact trailing block |
| **Accept** | No inspect or question prompt ever starts a procedure |
| **Size** | S (backend) |

#### Change 7 — Deterministic retrieval, no raw payloads (requirement 7)

| | |
|---|---|
| **Existing** | `_extract_evidence_context`, `_select_text_excerpt`, `_retrieve_document_content`; tools `read_pdf`/`read_text`/`read_docx` in `_tools_for_intent`; ReAct loop |
| **Current** | 8-sentence cap loses 3/8 facts; `read_pdf` returns 60,034 characters cut to 12,000 [T] |
| **Proposed** | `retrieval.py`: split sections into clause or paragraph passages (join headings to following text, keep page, section, paragraph, row); score per requested item with an item word list plus prompt words, rarity-weighted; take the best 3 per item, in document order. If an item is not found and budget allows, **sweep** the remaining passages in further calls; only a full sweep may report `not_found`. Document questions never use the ReAct loop or raw readers. General non-document tasks keep the loop with budgeted tool results |
| **Contract** | `coverage.documents[].passages_*`, `pages_reviewed` |
| **Files** | new `retrieval.py`, `answering.py`; `engagement_assistant.py` |
| **Tests** | 8/8 facts in context for 1-page and 9-page fixtures; reworded holdouts written by someone other than the word-list author; page-break clauses; DOCX and OCR; table path tests unchanged |
| **Risks** | Unfamiliar wording defeats a word list (the sweep limits, not removes, this); passage splitting on poor OCR; sweep latency on long files (cap and report) |
| **Accept** | **All 8 facts in the model context** for both synthetic agreements, in auto and extraction modes |
| **Size** | L |

#### Change 8 — Source references (requirement 8)

| | |
|---|---|
| **Existing** | `evidence_references[].source_locations`; free-text answers |
| **Current** | References list pages touched, not which claim came from where |
| **Proposed** | Model returns JSON per item (`found`, `value`, `quote`) using Ollama `format`. **Backend assigns the source** by finding the quote in the passages (the prototype's one wrong rejection was a correct quote with an invented ID). `found` requires: quote present; every figure and date in the value inside the quote; quote contains a cue for that item; quote not reused for an unrelated item. Otherwise `needs_review`. Answer text is rendered by the backend from items, so each stated fact carries evidence ID and location. Invalid JSON: one retry, then show retrieved passages and say no verified answer. Table path: model prose kept; every figure, date and identifier is matched to retrieved values, unmatched ones listed in `unverified_claims` with status `PARTIAL` |
| **Contract** | `final.answer` |
| **Files** | `answering.py`, `engagement_assistant.py` |
| **Tests** | Invented quote; wrong item; invented number; wrong source ID; reused quote; injection text inside a document; invalid JSON |
| **Risks** | A true quote can still be misread (cue checks reduce, do not remove); strict matching rejects OCR variants; **table-path prose cannot be fully verified** (see decision D3) |
| **Accept** | In verified mode, 100% of `found` items have a checked citation. Real model: at least 7/8 correct in each of 3 runs, no invented value presented as found |
| **Size** | L |

#### Change 9 — Report missing information (requirement 9)

| | |
|---|---|
| **Existing** | `metadata.missing_information` (type-level only) |
| **Current** | Model decides; says "not detailed" about text it never received [T] |
| **Proposed** | Status per requested item per document; `not_found` only after full review, else `not_found_in_reviewed`; unreadable pages named; rendered under "Not found". A request for an unsupported output (clean workbook, Word, mapping) returns `UNSUPPORTED` saying what is possible |
| **Contract** | `items[].status`, `status` |
| **Files** | `answering.py`, `task_router.py` |
| **Tests** | Agreement lacking a dispute clause; partial coverage; unreadable page; unsupported output |
| **Risks** | Frequent "needs review" may feel unhelpful; measure the rate |
| **Accept** | Absent facts are never filled in; every requested item appears with a status |
| **Size** | M |

#### Change 10 — Preserve calculations and security (requirement 10)

| | |
|---|---|
| **Existing** | `multi_pass_reconcile`, reconciliation route, authorisation in `_authorize` and `_stage_evidence`, existing tests |
| **Current** | 209 passed, 1 skipped [T] |
| **Proposed** | **Before any change** record golden results (summary, match IDs, totals) for synthetic fixtures. Freeze checksums of existing test files and of engine and reporter files. New retrieval runs only on already authorised, staged evidence; the model gets no new tool |
| **Contract** | `reconciliation` payload unchanged |
| **Files** | tests only: `test_reconciliation_golden.py` |
| **Tests** | Golden comparison; cross-engagement evidence ID rejected in every new path; client role refused |
| **Risks** | A shared edit in `engagement_assistant.py` altering the deterministic route |
| **Accept** | Golden results identical; existing test files byte-identical and passing |
| **Size** | S |

#### 2.1 Acceptance gate

| # | Criterion (not to be weakened) | Measured by | Today |
|---|---|---|---|
| A1 | All 8 synthetic facts reach model context | deterministic test | 5–8/8 |
| A2 | No request silently exceeds the window | guard + per-call counts | fails |
| A3 | Three files represented or omissions reported | coverage test | fails |
| A4 | No empty tool display, live or replayed | contract test + interface expression | fails |
| A5 | At least 30 routing prompts (43 planned) | router test | 21/43 |
| A6 | Important claims have source references | verifier tests; D3 for tables | not met |
| A7 | Reconciliation and security tests unchanged | golden + checksums | baseline |
| A8 | Real model ≥7/8 in each of 3 runs, none invented | opt-in evaluation | 3–8/8 |
| A9 | 3 unfamiliar non-confidential documents of yours | manual | not done |

A failed criterion is reported as failed. Changing a threshold needs your approval.

---

### 3. Sequence, dependencies, complexity

| Order | Work | Depends on | Size | Gate |
|---|---|---|---|---|
| 1 | R0–R5: backup, ignore, untrack, checkpoint | your approvals | S | **before any code** |
| 2 | Baseline: golden results, checksums, evaluation script | 1 | S | |
| 3 | Contract agreed (Part 3) | none; can happen now | S | **Antigravity waits for this** |
| 4 | Change 1 events | 2, 3 | M | A4 |
| 5 | Changes 4, 5, 6 routing | 2 | M | A5 |
| 6 | Change 7 retrieval | 2 | L | A1 |
| 7 | Change 2 budget and guard | 6 | L | A2 |
| 8 | Changes 8, 9 answers | 6, 7 | L | A6, A8 |
| 9 | Change 3 multi-document | 7, 8 | M | A3 |
| 10 | Antigravity interface work | 3; verify against 4, 8, 9 samples | M–L | |
| 11 | Acceptance run, change 10 | all | S | A7, A9 |
| parallel | Passwords P1–P6 | 1; its interface after P1 | M | |

Rough effort **[J]**, in focused working days: data protection 0.5; passwords 1–1.5; Phase 1A backend 6–9; interface 2–3. These are estimates, not measurements; retrieval and verification carry the most uncertainty. Steps 4 and 5 alone remove the `{}` display and most misrouting, and can be released first.

**Coordination:** one agent per file at a time. Backend owns everything outside `web/static/`; Antigravity owns `index.html`. Passwords touch `platform_api.py`, `auth.py`, `db.py`, `cli.py`; Phase 1A touches `platform_api.py` only at one model call.

---

### 4. Decisions and approvals

Tracked in **Part 0**.

---

### Appendix A — 43 routing prompts

Evidence attached. `D` document inspection, `R` reconciliation, `N` general with reconciliation disabled. ✗ = fails today [T].

| # | Prompt | Capability | Expect | Today |
|---|---|---|---|---|
| 1 | Inspect this bank statement | auto | D | ✓ |
| 2 | Check this bank statement | auto | D | ✗ |
| 3 | Analyse this bank statement | auto | D | ✗ |
| 4 | Tell me what this bank statement contains. | auto | D | ✓ |
| 5 | Summarize this bank statement. | auto | D | ✓ |
| 6 | Review the bank and book columns in this file | auto | D | ✗ |
| 7 | Does this sheet show bank vs book differences? | auto | D | ✗ |
| 8 | Inspect this bank statement | reconciliation | D | ✗ |
| 9 | Please inspect this file. | document_extraction | D | ✓ |
| 10 | Extract the financial columns and first five transactions. | auto | D | ✓ |
| 11 | Has this statement already been reconciled? | auto | D | ✗ |
| 12 | What does the reconciliation column mean? | auto | D | ✓ |
| 13 | Summarise this agreement and identify the important clauses. | auto | D | ✗ |
| 14 | Identify the parties, effective date, duration, monthly fee, payment terms, confidentiality and dispute resolution in this agreement. | auto | D | ✗ |
| 15 | Extract the parties and monthly fee from this contract | auto | D | ✓ |
| 16 | What is the monthly fee? | auto | D | ✗ |
| 17 | What does the termination clause say? | auto | D | ✗ |
| 18 | Who are the parties? | auto | D | ✗ |
| 19 | Summarise this sample agreement | auto | D | ✗ |
| 20 | Is there a duplicate clause in this contract? | auto | D | ✗ |
| 21 | Are there any anomalies in the wording of this lease? | auto | D | ✗ |
| 22 | When does the rent agreement expire? | auto | D | ✗ |
| 23 | What is the monthly fee? | reconciliation | D | ✗ |
| 24 | Summarise this agreement | sampling | D | ✗ |
| 25 | Reconcile these | auto | R | ✓ |
| 26 | Reconcile them | auto | R | ✗ |
| 27 | Please reconcile. | auto | R | ✗ |
| 28 | Reconcile the bank and book | auto | R | ✓ |
| 29 | Perform bank/book reconciliation. | auto | R | ✓ |
| 30 | Perform reconciliation on these files | auto | R | ✓ |
| 31 | Please reconcile this bank statement with the books. | auto | R | ✓ |
| 32 | Match the bank statement against the ledger | auto | R | ✗ |
| 33 | Go ahead | reconciliation | R | ✓ |
| 34 | Do not reconcile this bank statement. Inspect its columns and sample rows instead. | reconciliation | D | ✓ |
| 35 | Please don't perform any kind of bank reconciliation, only describe the file | auto | D | ✓ |
| 36 | Do not reconcile these files. | reconciliation | N | ✓ |
| 37 | Without reconciling anything, list the worksheets | auto | D | ✓ |
| 38 | Find duplicate payments in this ledger | auto | duplicates | ✓ |
| 39 | Detect duplicates | auto | duplicates | ✓ |
| 40 | Run a Benford analysis on the amounts | auto | anomalies | ✓ |
| 41 | Flag unusual transactions | auto | anomalies | ✗ |
| 42 | Select an audit sample of 25 transactions | auto | sampling | ✓ |
| 43 | Profile the data quality of this dataset | auto | profiling | ✗ |

Add before implementation: question-form procedure requests ("Can you reconcile these two?"), no-evidence variants, and Nepali or Hindi samples if your users write them.

---

## Part 3 — Assistant event contract

**Version 1 — PROPOSED, awaiting approval.** Antigravity should not change the chat interface until this is agreed.
**Applies to:** `POST /api/engagements/{id}/assistant/turn` (SSE), session replay `GET .../assistant/sessions/{sid}`, and the legacy administrator stream `POST /api/chat`.

### C1 Compatibility rules

1. Every change is **additive**. No existing field is removed, renamed or given a new type.
2. `preview.error` stays a **string** (an existing test relies on it). Machine codes go in `error_code`.
3. Clients must ignore unknown fields and unknown event names.
4. Absent or `null` means **unknown**. It never means success or "complete".
5. Exactly one terminal event (`final` or `error`) ends every turn.

### C2 Fields on every event (new)

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | int | `1` |
| `turn_id` | string | Same for all events of one turn |
| `seq` | int | Starts at 1, increases by 1 |
| `session_id` | string | Scoped assistant only |

### C3 Events

Order: `clarity`, then any number of `status` / `tool_start` / `tool_result`, then `final` or `error`.

#### C3.1 `clarity`

Existing fields stay (`target_files`, `evidence_references`, `evidence_statuses`, `context_truncated`, `recommended_tools`, `lessons_applied`, `rag_sources`). New:

```json
{
  "plan": {
    "action": "extract",
    "items": ["parties", "monthly fee"],
    "evidence_ids": ["ev_a", "ev_b"],
    "reason_code": "read_request"
  },
  "capability": {
    "requested": "reconciliation",
    "applied": "extract",
    "overridden": true,
    "reason": "The message asks to read the document, so reconciliation was not run."
  }
}
```

`plan.action`: `inspect`, `question`, `extract`, `reconcile`, `duplicates`, `anomalies`, `profile`, `sample`, `compare`, `export_unsupported`, `clarify`, `chat`.
`capability.applied` is the `action` that ran. The internal task mode is **not** published: existing consumers find the reconciliation result by looking for the word `reconciliation`, and publishing it as a value in `clarity` would hide the result from them.

#### C3.2 `status`

```json
{ "step": 2, "message": "Reading agreement_2.pdf (2 of 3)…", "phase": "retrieve",
  "document_index": 2, "document_total": 3 }
```

`phase`: `prepare`, `extract`, `retrieve`, `model`, `verify`, `procedure`.

#### C3.3 `tool_start`

```json
{ "call_id": "c2", "step": 2, "tool": "read_document_intelligence",
  "arguments": { "evidence_id": "ev_a", "question": "..." } }
```

`arguments` is always an object, possibly empty.

#### C3.4 `tool_result` — identical shape on every route

```json
{
  "call_id": "c2", "step": 2, "tool": "read_document_intelligence",
  "ok": true,
  "arguments": { "evidence_id": "ev_a" },
  "preview": { "data": { "...": "bounded, display-safe result" } },
  "preview_truncated": false,
  "result_hash": "61b3cfa194f2ae5d",
  "duration_ms": 240,
  "data": { "...": "DEPRECATED copy of preview.data, kept for one release" }
}
```

Failure:

```json
{ "call_id": "c2", "step": 2, "tool": "read_document_intelligence", "ok": false,
  "arguments": { "evidence_id": "ev_a" },
  "preview": { "error": "Extraction returned metadata but no readable source content." },
  "error_code": "no_readable_content" }
```

Guarantees:

- `preview` is always present and holds exactly one of `data` (non-empty object) or `error` (non-empty string).
- `arguments` is always present.
- If a tool legitimately returns nothing: `preview.data = {"message": "The tool returned no records."}`.
- Reconciliation keeps its full existing result under `preview.data`; it is not shortened.

#### C3.5 `final`

Existing fields stay (`content`, `session_id`, `status`, `evidence_references`, `retrieved_evidence_ids`, `retrieval_partial`, `context_truncated`, `reconciliation`). `content` remains Markdown. New:

```json
{
  "status": "PARTIAL",
  "answer": {
    "mode": "verified_items",
    "items": [
      { "evidence_id": "ev_a", "key": "monthly_fee", "label": "Monthly fee",
        "status": "found", "value": "INR 1,85,000 exclusive of GST",
        "citations": [ { "evidence_id": "ev_a", "filename": "service_agreement.pdf",
                         "page": 1, "sheet": null, "row": null, "cell": null,
                         "section": null, "paragraph": null,
                         "quote": "The Client shall pay a monthly fee of INR 1,85,000 exclusive of GST." } ] },
      { "evidence_id": "ev_a", "key": "dispute_resolution", "label": "Dispute resolution",
        "status": "not_found_in_reviewed", "value": null, "citations": [] }
    ],
    "unverified_claims": []
  },
  "coverage": {
    "complete": false,
    "documents": [
      { "evidence_id": "ev_a", "filename": "service_agreement.pdf", "status": "included_partial",
        "reason_code": "relevant_passages_only",
        "passages_included": 8, "passages_total": 124, "pages_reviewed": [1, 3, 5], "pages_total": 9 },
      { "evidence_id": "ev_c", "filename": "scan.pdf", "status": "omitted",
        "reason_code": "turn_document_limit" }
    ]
  },
  "context": {
    "window_tokens": 4096, "reserved_output_tokens": 700,
    "largest_estimated_prompt_tokens": 910, "largest_evaluated_prompt_tokens": 327,
    "model_calls": 1, "truncated": false, "answer_cut_short": false
  },
  "warnings": [ { "code": "capability_overridden", "message": "…", "evidence_id": null } ]
}
```

| Field | Values |
|---|---|
| `status` | `COMPLETED`, `PARTIAL` (something omitted or unverified), `NEEDS_INPUT`, `NOT_FOUND`, `UNSUPPORTED` |
| `answer.mode` | `verified_items` (every item cited or marked), `free_text_checked` (model prose with figure checks), `deterministic` (engine result) |
| `items[].status` | `found`, `needs_review`, `not_found` (whole document reviewed), `not_found_in_reviewed` (only part reviewed), `unreadable` |
| `coverage.documents[].status` | `included_full`, `included_partial`, `omitted`, `unreadable` |
| `reason_code` | `relevant_passages_only`, `context_budget`, `turn_document_limit`, `extraction_failed`, `unsupported_format`, `retired_or_deleted`, `model_failed`, `extraction_limit` (the extractor stopped at its page or row limit), `location_requested` (only the page, paragraph or row asked for was read) |

For `free_text_checked` answers `answer.verified_claims` lists each figure matched to a source cell, and `answer.unverified_claims` lists figures that could not be matched.

Invariants (tested):

- Every selected evidence ID appears **exactly once** in `coverage.documents`.
- `status = found` requires at least one citation whose quote occurs in that evidence.
- `coverage.complete` is true only if every document is `included_full`.
- `COMPLETED` is not allowed when any document is `omitted` or `unreadable`.

#### C3.6 `error`

```json
{ "code": "context_exceeded", "message": "…plain language…", "retryable": true,
  "session_id": "…", "retrieved_evidence_ids": ["ev_a"], "coverage": { "...": "if known" } }
```

| `code` | `retryable` |
|---|---|
| `unavailable`, `timeout`, `invalid_response`, `ollama_http_error`, `request_failed` | yes |
| `model_unavailable` | no |
| `context_exceeded` (new) | yes, with fewer files or a narrower question |
| `tool_selection_failed` | yes |
| `document_retrieval_empty`, `document_answer_failed`, `invalid_dataset`, `mapping_ambiguous`, `reconciliation_failed`, `assistant_execution_failed` (existing) | no, except `document_answer_failed` |

### C4 Request body (additive)

```json
{ "prompt": "What is the monthly fee?", "evidence_ids": ["ev_a"], "session_id": null,
  "task_mode": "auto", "preferences": { "style": "standard", "mode": "audit" } }
```

- `preferences` is new and optional. It shapes wording only and **never** affects routing.
- Until the interface sends it, the server removes a trailing `[Response preferences: …]` block and a leading `Capability name:` prefix **before** routing.

### C5 Replay

`GET .../sessions/{sid}` returns `events` as `{event, data, at}`. For stored events written before this contract, the server fills missing `preview` from `data` or `error`, and missing `arguments` from the matching `tool_start`, **at read time**. Session files are not rewritten.

### C6 Agreement checklist

- [ ] Coordinator approves the contract
- [ ] Antigravity confirms every field the interface needs is present
- [ ] Backend publishes sample streams generated by tests (`tests/fixtures/events/*.sse`)
- [ ] Contract frozen; later changes need a version note here

---

### C7 Document API (Phase A, implemented)

Audit team only (`ADMIN`, `AUDITOR`) and only for engagements the user may access; clients receive 403, signed-out callers 401, other engagements 404. Every response below has a fixture in `tests/fixtures/api/` generated by `tests/test_phase_a.py`; event streams are in `tests/fixtures/events/`.

| Endpoint | Purpose | Fixture |
|---|---|---|
| `POST /api/evidence/upload` (existing) | Upload one file; the response now adds `evidence.format` | `upload.json` |
| `GET /api/engagements/{id}/documents` | Inventory: format, indexed state, document type, pages, passages, tables, warnings | `inventory.json` |
| `POST /api/engagements/{id}/documents/index` | Body `{evidence_ids?}`; extract and store; per-file `indexed` / `failed` / `skipped` (20 per call) | `index.json` |
| `GET /api/engagements/{id}/documents/{evidence_id}` | Extraction detail: metadata, clause candidates, field candidates, tables, warnings | `extraction_detail.json` |
| `GET /api/engagements/{id}/documents/search?q=&page=&evidence_id=&limit=` | Retrieval over indexed passages; reports documents not searched | `search.json` |
| `POST /api/engagements/{id}/documents/compare` | Body `{evidence_ids (2 to 8), items?}`; deterministic comparison with quotations | `compare.json` |
| `GET /api/engagements/{id}/documents/{evidence_id}/download` | The stored original, only if its hash still matches (409 if not) | none (binary) |
| Preview | `GET /api/evidence/{id}/preview` (existing, unchanged) | none |
| Question answering and coverage | `POST /api/engagements/{id}/assistant/turn` (C3, `final.answer` and `final.coverage`) | `events/*.sse` |
| Replay | `GET .../assistant/sessions/{sid}` (events normalised at read time) | `session_replay.json` |

`evidence.format` and inventory `format`:
`{declared, detected, effective, matches_extension, readable, method, detail, mime_type}`. Detection reads the file's content (signatures, Office structure, JSON, delimited text), not its name. A file named `.csv` that is really a PDF is read as a PDF and carries a `format_mismatch` warning.

Comparison `items[].comparison` is `same`, `different` or `cannot_compare`; `status` is `located` or `not_located`. **Not located means the wording search found nothing, not that the document is silent.** Every located entry carries a quotation and location, and the whole result is marked `review_required`.

Search never interprets user text as query syntax. Retired evidence is excluded. The index (`audit_output/document_index.sqlite3`) holds derived data only and is rebuilt if the file, its hash or the passage rules change.

Request body addition for the assistant turn: `preferences: {style}` (wording only).

### C8 Artifact delivery contract (Phase B, implemented, version 1)

Any assistant task that creates a file uses this one mechanism. Audit team only; engagement-scoped; other engagement 404, client 403, signed out 401.

**In the event stream (no new event name):**
1. `tool_start` / `tool_result` with `tool: "create_file"`. On success `preview.data = {filename, download_url, artifact_id, file_type, size_bytes, artifacts: [Artifact]}` (the existing interface already renders this as a download card). On failure `ok:false` and `preview.error` names the file and the reason.
2. `final.artifacts: [Artifact]` (all files of the turn, including failed ones, which have `status: "FAILED"`, `error`, and `download_url: null`). `final.status` is `COMPLETED_WITH_WARNINGS` when some files failed and `FAILED_OUTPUT` when none were created.

**Artifact:** `{contract_version:1, artifact_id, filename, file_type (xlsx|csv|pdf|pptx|docx|json|md|txt), mime_type, size_bytes, status (GENERATING|READY|FAILED), error, kind, description, download_url, engagement_id, session_id, turn_id, lineage:{evidence_ids, dataset_ids, operation_id, generator}, sha256, created_at, completed_at}`.

| Endpoint | Purpose |
|---|---|
| `GET /api/engagements/{id}/artifacts?session_id=&limit=&offset=` | List (newest first) with `total` |
| `GET /api/engagements/{id}/artifacts/{artifact_id}` | Metadata |
| `GET /api/engagements/{id}/artifacts/{artifact_id}/download` | The file: real `Content-Type`, `Content-Disposition: attachment`, `nosniff`; cookie or bearer auth; 409 if not READY or changed since creation; every download is written to the audit log |

No endpoint accepts a path or file name. A `READY` artifact has passed existence, non-empty and format checks.

### C9 Data results in chat, and contextual data routes (Phase B, implemented)

**Chat:** a data request returns `tool_result` events for `load_datasets`, `analyze_dataset`, `apply_cleaning`, `create_file`, then `final` with the usual `content` (markdown, including a table) and additive fields:
- `final.analysis = {plan, result, checks, sources, assumptions, limitations, operation_id, dataset_id, evidence_id}`; `result.kind` is `scalar | table | findings | comparison | summary | cleaning_proposal`; tables carry `columns`, `rows` (the first 20 only, in events and `final.analysis`), `row_count`, `dataset_id`; the full table is `GET .../data/datasets/{dataset_id}/rows` or the attached file.
- `final.clarification = {question, options, field}` with `status: "NEEDS_INPUT"` when the request is ambiguous; the user answers in chat.
- `final.cleaning = {dataset, applied}` after "apply the safe steps"; `final.artifacts` as in C8.
- Each `check` is `{check, passed}`; a failed check sets `status: "COMPLETED_WITH_WARNINGS"`.

**Optional contextual routes (audit team, engagement-scoped, JSON errors `{"error": message}`; 400 invalid request, 404 not found):**

| Endpoint | Purpose |
|---|---|
| `GET /api/engagements/{id}/data/datasets?kind=&limit=&offset=` | Datasets created from chat (`source` / `derived`) |
| `GET .../data/datasets/{dataset_id}` | Metadata, full profile (types, roles, missing, ranges, quality score and formula), lineage |
| `GET .../data/datasets/{dataset_id}/rows?offset=&limit=` | Page of rows (limit at most 500) with `source` location such as `Sheet1!57` |
| `GET .../data/datasets/{dataset_id}/anomalies` | Findings with class, method, caveats |
| `GET .../data/history?kind=` | Analysis, cleaning, join, comparison and transform operations |
| `GET .../data/comparisons/{id}/matches?category=` | Match rows with method, score, differences |
| `POST .../data/transform` | `{dataset_ids, steps:[{op, params}], preview?, name?}`; unknown operations or columns are rejected before anything runs |
| `POST .../data/relationships` / `join` / `compare` | Candidate keys with evidence; join preview (counts, cardinality, warnings) then `execute` (+ `confirm_expansion` when rows would multiply); comparison with categories |
| `POST .../data/cleaning/propose` / `cleaning/{proposal_id}/apply` | Proposal items with originals → proposed, reason, count, confidence, approval flag; apply takes `approvals:[{id, choice?, value?}]` and creates a new dataset |
| `POST .../data/datasets/{dataset_id}/export` | `{format: xlsx|csv}` → `{artifact}` (C8) |

The operations are `select, rename, filter, sort, limit, derive, standardise_text, trim_whitespace, standardise_dates, convert_type, normalise_numbers, merge_categories, fill_missing, drop_blank_rows, remove_rows, deduplicate, split_column, date_period, group_aggregate, pivot, unpivot, combine`. Nothing deletes duplicates, fills blanks, re-reads ambiguous dates or removes outliers without an explicit choice in the request.

## Part 4 — Interface specification for Antigravity

**Backend status (2 Dec):** the contract in Part 3 and the document API in C7 are implemented and covered by fixtures. Start from `tests/fixtures/events/*.sse` and `tests/fixtures/api/*.json`.

**Paste-ready brief for Antigravity:** Read Parts 3 and 4 of `GENESISAI_REPORT.md`. You own only `audit_agent/web/static/index.html`; do not edit Python, tests, databases or `audit_output/`. Implement the interface against the real fixtures: tool results (never an empty box), document coverage and omissions, verified answers with quotations and locations, needs-review and not-found states, loading, cancellation and errors, capability selection and reset, live and replay consistency, and the C7 document inventory, search, comparison and download. Report what you checked in a browser and what you did not.

**Owner:** Antigravity. **Only code file:** `audit_agent/web/static/index.html`. Do not edit Python, tests, databases or `audit_output/`.

### U0 Rules

1. Show only what the server says. Never infer success, completeness or a source.
2. Missing field = unknown. Older events and older servers must still render.
3. Escape every server string (`esc`), including quotes and filenames; document text is untrusted.
4. Keep the existing design system, themes, reduced-motion handling and role visibility. No redesign of unrelated screens.
5. Never show colour alone; every state has words.

Line numbers are as of 1 December 2026 and may drift.

### U1 One shared event handler

Today the same events are handled in several places [S]:

| Place | Around line |
|---|---|
| Chat stream (`sendChat`) | 9284, `tool_result` at 9384 |
| Work console stream | 9988–10045 |
| Chat session replay | 9085–9110 |
| `Assistant.renderHistory` / `traceStep` | 4172–4202 |
| Reconciliation via assistant | 5943 |
| `runProcedureFallback` | 7120–7170 |

Create one set of pure functions (`normaliseEvent`, `renderToolResult`, `renderCoverage`, `renderAnswer`, `errorView`) and use them everywhere, so live and replayed chat cannot differ. Match `tool_start` to `tool_result` by `call_id`, falling back to `step:tool`.

### U2 Tool-result rendering

| Condition | Display |
|---|---|
| running | step name, spinner, "Running" |
| `ok: true` | "Done", duration if present, readable summary of `preview.data`; raw JSON behind "Show details" |
| `ok: false` | "Failed", `preview.error` in plain text, visible without expanding |
| `preview` missing (old data) | use `data`, then `error`; if neither: "No details were recorded for this step." |
| `preview_truncated` | "Details shortened for display" |

Never print `{}`, `undefined` or an empty box. Replay must create a step even if only the result was stored.
Readable summaries: document read → file, pages, passages; reconciliation → existing summary and download cards (keep `appendReportArtifactCards`); parse → rows and columns.

### U3 Document coverage

Under every answer with `coverage`, a collapsible **"Documents reviewed (2 of 3)"**:

| `status` | Label | Tone |
|---|---|---|
| `included_full` | Reviewed fully | ok |
| `included_partial` | Reviewed in part — "8 of 124 passages, pages 1, 3, 5 of 9" | info |
| `omitted` | Not reviewed — reason | warn |
| `unreadable` | Could not be read — reason | alert |

Open by default when anything is omitted or unreadable. Give every `reason_code` a sentence, and show unknown codes as "Reason not described". Extend `renderEvidenceUsedStrip` (line 9202) rather than adding a second strip. When `coverage` is absent, keep today's strip and do not claim completeness.

### U4 Truncation and omission warnings

Show a banner above the answer when any of these is true:

| Condition | Text |
|---|---|
| any document `omitted` | "Some selected files were not reviewed: {names}." |
| `context.answer_cut_short` | "The answer was cut short. Ask for fewer items." |
| `context.truncated` or `context_truncated` without coverage | "Only part of the content was given to the model." |
| `status = PARTIAL` with `unverified_claims` | "Some figures could not be matched to a source." |

Do not show a green "complete" state unless `coverage.complete === true`. Token numbers belong in details, not the banner.

### U5 Active capability

- A chip beside the composer always shows the capability that will be sent; "Automatic" when none. It can be cleared in one action.
- **After sending, return to Automatic** unless the user explicitly pins it. Do not restore a saved capability on load (`activeCapability`, line 8472); remove the saved value.
- When `clarity.capability.overridden`, show its `reason` inline.
- Send `task_mode` and the new `preferences` object. Stop appending `[Response preferences: …]` and the `Capability name:` prefix to the prompt (`preamble()` line 8488, `chatCapabilityPrompt` line 9632) **only after** the backend that accepts `preferences` is deployed.
- Update the preference panel text that says instructions are prefixed to your message.

### U6 Answers, sources and missing information

For `answer.mode = verified_items`:

- Render `content` as today. Add a source marker per `found` item that opens: filename, page / sheet / row / paragraph, and the exact quote. If a location part is null, omit it; never invent "Page 1".
- Group by document when there are several, with a comparison table when items repeat.

| `items[].status` | Label |
|---|---|
| `found` | value + source |
| `needs_review` | "Needs review" + value + quote |
| `not_found` | "Not stated in the document" |
| `not_found_in_reviewed` | "Not found in the parts reviewed" |
| `unreadable` | "Could not be read" |

List missing items together under **"Not found"**. They are information, not errors.
`free_text_checked`: render prose; list `unverified_claims` under "Check these figures". Do not add source markers the server did not send.

### U7 Loading states

- On send: user turn appears at once; "Preparing" until the first event.
- Use `status.phase` and `document_index/total`: "Reading file 2 of 3". No invented percentage.
- After 20 s without an event: "The local model is still working." Several files can take over a minute.
- **Stop** stays available; after stopping say what had completed, and keep it in view.
- Switching session or engagement cancels rendering of the old stream (existing `_streamToken`).
- Announce progress and the final result through a polite live region.

### U8 Error states

| `code` | Message and action |
|---|---|
| `unavailable` | Local model is not reachable. Retry. Admin: link to Local model |
| `timeout` | The model took too long. Retry, or select fewer files |
| `model_unavailable` | The configured model is not installed. No retry; admin link |
| `context_exceeded` | Too much content for one request. Choose fewer files or a narrower question |
| `document_retrieval_empty` | No readable content in the selected files. Open evidence register |
| `document_answer_failed` | Content was found but no reliable answer was produced. Retry |
| reconciliation and dataset codes | Server message, link to reconciliation workspace |
| unknown | Server message |
| stream ends with no terminal event | "The response ended before completion." Retry |
| `NEEDS_INPUT` | Normal assistant message with a "Select evidence" button |
| `UNSUPPORTED` | Normal message; no error styling |

Show Retry only when `retryable` is true. Keep the user's text and selected files for retry. Show coverage on errors when sent.

### U9 Password screens (after backend P1, P2, P5)

Change-password form for every role; administrator reset in user management; persistent notice when `password_is_default`; throttling message with wait time. Passwords are never stored or logged by the interface.

### U10 Tests and acceptance

Use the backend's sample streams in `tests/fixtures/events/`. Extract the pure functions and test them under Node, as `tests/test_ollama_runtime_status.py` does (add your own test file).

| # | Accept when |
|---|---|
| F1 | Every sample, live and replayed, shows no empty tool result |
| F2 | Replay looks the same as live for the same events |
| F3 | A session saved before this change renders without blank steps |
| F4 | Three-file sample shows all three files with status |
| F5 | Every omission and truncation sample shows its warning |
| F6 | Each `found` item opens its quote and location |
| F7 | All missing-item statuses are visible and distinct in words |
| F8 | Capability returns to Automatic after send; override is explained |
| F9 | Every error code has its message; Retry only when allowed |
| F10 | `node --check` passes; no console errors for administrator, auditor and client; keyboard and 375 px width usable |

Report what you verified in a browser and what you did not.

---

### U11 Orchestrated tasks (Phase C, C10) — brief for Antigravity

**Paste-ready brief:** Read C10 in Part 3 and this section of `GENESISAI_REPORT.md`. You own only `audit_agent/web/static/index.html`; do not edit Python, tests, databases or `audit_output/`, and do not create a module, page or navigation item: everything appears in the central chat. Render `plan` and `step` events as one task card inside the conversation, from the real fixtures `tests/fixtures/events/orchestration_*.sse` (compound, needs_input, resumed, partial, failed). No permanent mock data. Report what you checked in a browser and what you did not.

**Fixtures (real server output, synthetic files):** `orchestration_compound.sse` (4 steps, all completed, 2 files), `orchestration_needs_input.sse` (a question; later steps skipped), `orchestration_resumed.sse` (the answer; `plan.resumed`, carried-over step), `orchestration_partial.sse` (one step failed, one unsupported, outcome `PARTIAL`), `orchestration_failed.sse` (outcome `FAILED`, ends with `error` `plan_failed`).

**Rules**
1. Show only what the server says. Never infer a step's result, progress or the task's outcome. Progress is "N of total_steps finished" counted from terminal `step` events; no percentage.
2. A turn without `plan` renders exactly as today. Unknown event names and unknown `final.status` values must not break rendering; show an unknown `final.status` as a warning with the text of `final.content`.
3. Escape every server string. Never colour alone: every state has words.

**Task card**
- On `plan`: add one card listing `steps` in order (number, `title`, capability, `depends_on` shown as "after step n"), each `pending`. On resume (`plan.resumed: true`) add a new card headed "Continuing your task".
- On `step`: update the row with the same `step_id` (never by position). State words: `pending` "Waiting", `running` "Working…" (live region, polite), `completed` "Done", `partial` "Partly done" with `detail`, `needs_input` "Needs your answer", `unsupported` "Not available" with `error`, `failed` "Failed" with `error`, `skipped` "Not run" with `reason`. `completed` and `partial` show `summary`. `carried_over: true` shows "Done earlier".
- Group the tool events (`tool_start`/`tool_result`, matched by `call_id`) that arrive between a step's `running` and its terminal event under that step, in the existing trace area. Do not use the tool events' `step` numbers as plan step numbers.
- `step.artifacts` and `create_file` results are the same files: show each once, by `artifact_id`, with the existing authenticated download (C8). A `FAILED` artifact has no download button and shows its `error`.

**Questions and answers**
- A `needs_input` step shows `needs_input.question` and one button per `options` entry (sends that text as the next message). Always allow a typed answer too (for example "ledger_a is the bank book" or "Code = Code"). Keep sending `session_id`: the server holds the question for that session only. Show later `skipped` steps as "Not run: waiting for your answer".
- After a page reload the card and question are rebuilt from the replayed events; the composer stays in the same session.

**Outcome**
- Take the outcome from `final.orchestration.status` (or from `error.orchestration` when `code` is `plan_failed`): `COMPLETED` "All steps completed" (only then); `PARTIAL` "Some steps could not be completed" with the failed/unsupported/skipped rows visible; `NEEDS_INPUT` "Waiting for your answer"; `UNSUPPORTED` "None of these steps is available yet"; `FAILED` "No step could be completed" (an error banner, but keep the card). `final.content` is the full text account and is always shown.
- Never show a success state for a card that has any step not `completed`.
- The reconciliation caution in `content` ("not independently verified") must stay visible; do not shorten it.

**Replay:** use the same function for live and replayed events (U1). `plan` and `step` events come back in order from `GET .../assistant/sessions/{id}`; sessions recorded before Phase C have none.

**Acceptance (use the five fixtures):** each renders without an error; a fixture replayed twice gives the same card as live; the compound fixture shows 4 rows Done and two download buttons; the needs-input fixture shows the question, the options and two "Not run" rows, and clicking an option sends only the option text in the same session; the resumed fixture shows the carried-over row as "Done earlier" and the run steps Done; the partial fixture shows Done, Failed and Not available and no success banner; the failed fixture shows an error banner with all rows; keyboard operation of the option buttons; no colour-only states; no horizontal page scroll at 390 px.

### U12 Files from chat requests: Word, Excel, PowerPoint, PDF, CSV, Markdown, text (Phase D, C11 and C12) — brief for Antigravity

**Paste-ready brief:** Read C8, C10, C11 and C12 in `GENESISAI_REPORT.md` and this section. You own only `audit_agent/web/static/index.html`; do not edit Python, tests, databases or `audit_output/`, and do not add a module, page or navigation item: files appear in the central chat, as they do today. The user now asks for a file in ordinary language, and what goes into it (a narrative, a clause matrix, findings, reconciliation results) and how it is presented is chosen by their words; one request can give several different files in one turn. The backend delivers them through the same artifact contract (C8) and the same events (C8, C10): **no new event or field was added**. Check your file cards against the real fixtures `tests/fixtures/events/output_*.sse` and `deliverable_*.sse`, fix the one confirmed card problem below, add the new file types, and report what you checked in a browser and what you did not.

**What changed on the backend (nothing new to subscribe to).** `final.artifacts[]` and `create_file` results now carry `file_type` `xlsx | docx | pdf | pptx | csv | md | txt`, `kind` `workpaper | report | presentation | export`, `mime_type`, `size_bytes`, `description` (the report title) and, for a failed file, `error` with `download_url: null`. Files are named `<base>_<role>.<ext>`, for example `agreement_summary.docx`, `agreement_matrix.xlsx`, `agreement_findings.csv`, `analysis_report.docx`, `analysis_summary.pptx`, `reconciliation_summary.docx`. The same name repeats across turns. A request gets exactly the files it names (asked only for a deck, only the deck arrives); a request with no named format gets the usual one (see C12). `final.status` is `COMPLETED_WITH_WARNINGS` when some files failed and `FAILED_OUTPUT` when none were created; a document answer keeps its own `PARTIAL` or `NOT_FOUND`. `final.answer` and `final.coverage` of a document answer are unchanged and still need to be rendered as in U3 and U6.

**Examples of requests the user can type (all handled by the backend):** "Summarize this agreement in clear paragraphs in a Word document." (one Word file of grounded paragraphs) · "Give me a tabular agreement summary in Excel." (one Excel clause matrix) · "Put the narrative summary in Word and the clause matrix in Excel." (two different files) · "Give me the findings as CSV, Markdown, or plain text." (three files) · "Reconcile bank versus books and prepare the Excel workpaper." · "Create a short PowerPoint of the reconciliation results." · "Export that result as a PDF and an Excel workpaper."

**Fixtures (real server output, synthetic files; every stream passes the event-contract validation):**

| Fixture | Shows |
|---|---|
| `output_word_and_powerpoint.sse` | an analysis answer with a Word and a PowerPoint file |
| `output_one_format_failed.sse` | PowerPoint `FAILED` (`error`, no `download_url`), Word `READY`, `COMPLETED_WITH_WARNINGS` |
| `output_reconciliation_word.sse` | reconciliation answer with only the Word summary (the user asked only for Word) |
| `output_orchestrated_reports.sse` | a compound task (C10) ending with exactly the Word report and the PDF that were asked for |
| `deliverable_word_summary.sse` | agreement summary in prose: one Word file, with `final.answer` and `final.coverage` |
| `deliverable_word_and_excel.sse` | narrative in Word and matrix in Excel from one request |
| `deliverable_text_formats.sse` | CSV, Markdown and text files in one turn |
| `deliverable_reconciliation_deck.sse` | only the existing reconciliation PowerPoint |
| `deliverable_one_failed.sse` | Word `FAILED`, Excel `READY` |

**Correction needed (confirmed in the current `index.html`):** `appendReportArtifactCards` and `reportArtifacts` match cards **by file name** and replace the earlier card. The same file name legitimately repeats: a second "Word report" in the same conversation is `analysis_report.docx` again, and its card replaces the first, whose download then disappears (the backend test `test_the_same_file_name_can_repeat_so_artifact_id_is_the_key` shows two different `artifact_id` and `download_url` for one name). Key final cards by `artifact_id`. The "Generating…" placeholder created from `tool_start` has no `artifact_id`: match it to its `tool_result` by `call_id` (fall back to `step` plus `tool`), then replace it with the card keyed by `artifact_id`. Show a file once even when it arrives in a `create_file` result, `step.artifacts` and `final.artifacts`. Do the same when replaying a session.

**Presentation**
1. Show the type from `file_type` in words (Word, Excel, PowerPoint, PDF, CSV, Markdown, Text), the size, and `description` as the subtitle. Icon colour styles exist for `xlsx`, `csv`, `pdf` and `docx`; add them for `pptx`, `md` and `txt` (the type word stays, colour is never the only cue).
2. Cards for `kind` `workpaper`, `report` and `presentation` may show a small "Draft - not reviewed" label (the files say so themselves). Never label them approved, final or reviewed.
3. A `FAILED` artifact shows its `error` and no download button; the turn banner for `COMPLETED_WITH_WARNINGS` and `FAILED_OUTPUT` already exists and applies to a failed file. Other files of the same turn stay downloadable.
4. Several files in one turn are listed together under the answer, in the order received (the order the user named them); each downloads independently with the authenticated fetch you already use; the saved name is `filename`. Do not merge, rename or group them by type.
5. Do not preview, convert or open these files in the page, and do not state anything about their contents beyond the card fields.
6. Do not tell the user what a file contains. The answer text (`final.content`) already lists the files and any "File not created" reasons; keep showing it in full.
7. Optional: the composer may offer example requests from the list above; nothing else is needed to request a file or to choose its content and presentation. Never add format or style pickers: the choice is made in the user's sentence.

**Acceptance (use the nine fixtures):** each renders without error; `output_word_and_powerpoint` and `deliverable_word_and_excel` show two cards with the right type words and working downloads; `deliverable_text_formats` shows three cards (CSV, Markdown, Text) with the right type words and icons; `output_one_format_failed` and `deliverable_one_failed` show one ready card, one failed card with its error and no button, and the warning banner; `deliverable_word_summary` shows one Word card together with the document answer and coverage; `deliverable_reconciliation_deck` shows only a PowerPoint card; `output_orchestrated_reports` shows each file once (not again under the step and the final); two turns in one session that both produce `analysis_report.docx` show two cards with different downloads; reload gives the same cards; keyboard operation of the download buttons; no horizontal scroll at 390 px.

### U13 Finance answers (GST, ROU) and the status endpoint (C13) — small brief for Antigravity

**Paste-ready brief:** Read C13 in `GENESISAI_REPORT.md`. You own only `audit_agent/web/static/index.html`. Nothing new to subscribe to: files arrive as before (C8). Optional, additive: (1) `final.finance` may be present (`kind`, `summary`, `assumptions`, `limitations`, `warnings`); show `assumptions` and `limitations` in the existing details area if you already do so for `final.analysis`, and do not restate the answer text. (2) Clarification questions with `field` `gst_roles`, `lease_inputs`, `reporting_date` and `workpaper_type` use the existing `NEEDS_INPUT` handling; the user answers in the composer. (3) `GET /api/server/status` (no sign-in) returns `{started_at, code_changed_since_start, features, notice}`; if `code_changed_since_start` is true, an unobtrusive "The server needs a restart to use the latest changes" line is enough. Do not add pages or navigation. Report what you checked in a browser and what you did not.

## Part 5 — How to reproduce the checks

The probe scripts are in this session's temporary folder and may be cleared:
`/private/tmp/claude-501/-Users-apple-Documents-audit-agent/5924a494-1adb-48aa-aebd-4da5dec46ff8/scratchpad/`

| Folder | Scripts | Covers |
|---|---|---|
| `assess/probes/` | `probe_intent`, `probe_single` | routing |
| `assess/probes/` | `probe_contract` | events, truncation |
| `assess/probes/` | `probe_loss`, `probe_window`, `probe_real` | agreement facts and context window |
| `assess/probes/` | `probe_formats`, `probe_recon`, `probe_routes`, `probe_security` | formats, reconciliation, routes, security |
| `plan/` | `probe_window_guard` | context refusal, token ratios, memory by window size |
| `plan/` | `probe_feasibility`, `probe_grouped`, `probe_peritem` | retrieval and verified-answer prototypes |
| `plan/` | `routing_cases`, `probe_preamble` | 43 routing prompts, preference text |

Run project tests in a copy, because `test_audit_agent.py` writes into the real `audit_output/`:

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -v
```

Permanent tests added: `tests/test_phase_a.py` (18 tests: document API, events, routing, budget, formats), `tests/test_reconciliation_golden.py` (4 tests, results recorded before any change). Later phases added `tests/test_phase_b.py` to `test_phase_e.py`, `tests/test_workpaper_delivery.py` (10) and `tests/test_finance_tools.py` (12); full list and counts are in C13.3. Regenerate fixtures with `GENESIS_WRITE_FIXTURES=1`.

Measurement scripts for the gate: `p1a/calibrate.py` (token estimator), `p1a/smoke_real.py` and `p1a/gate.py` (real-model runs, facts in context, interface expression) in the same temporary folder.
