# GenesisAI Backend Reports — Consolidated

_Client names and balance figures were anonymised on 2 December 2026. Counts, variances and results are unchanged._

**Canonical backend report.** Future backend audit and implementation updates should be added to this file instead of creating separate backend reports.

## Current status

- Latest Stage 1 completion: deterministic engagement-scoped procedure execution and preview integration metadata are implemented; the scoped assistant and ADMIN-only legacy chat route remain in place.
- Latest verification: `python3 -m unittest discover -s tests -v` — **113 tests, 0 failures, 1 skipped** on Python 3.9.6.
- Focused verification: `python3 -m unittest tests.test_stage1_security -v` — **14 tests, 0 failures**; `python3 -m unittest tests.test_stage1_2_procedures -v` — **6 tests, 0 failures**.
- The original pre-Stage 1 baseline was **93 tests, 0 failures, 1 skipped**.
- This completion did not change the database schema, reconciliation calculations, dependencies, or local Ollama integration. No frontend files were changed in this completion.
- Earlier report sections are historical snapshots; this status and the latest completion section at the end of this file take precedence for current implementation state.

## Initial Backend Technical Audit — pre-Stage 1

**Audit date:** 1 December 2026  
**Scope:** Read-only review of the existing Python application, local runtime, and all files under `tests/`. No application code, dependencies, schemas, or frontend files were changed.  
**Project:** `/Users/apple/Documents/audit-agent`

## Executive summary

GenesisAI is an existing local-first audit application, not a blank project. It already combines a local Ollama ReAct agent, deterministic audit tools, document parsing/OCR, a SQLite-backed platform with role and organisation controls, a versioned FTS5 knowledge store, evidence lineage, reconciliation, exception/workpaper workflows, and report generation. The project’s strongest pattern is that calculations and matches are deterministic tools while the model interprets the request and chooses tools.

The requested baseline test run completed with **93 tests, 0 failures, 1 skipped** using `unittest`. `pytest` is declared as an optional/full dependency but is not installed in the active Python environment; therefore `python -m pytest` could not run. The test suite uses the standard-library `unittest` framework, so it was still executable without installing anything.

Main architectural constraints to address before calling the product “Universal Audit Intelligence”:

1. There is no single canonical document/transaction model or explicit extraction-review pipeline. Parsers return heterogeneous dictionaries and format-specific metadata.
2. XLSX parsing chooses one best-scoring sheet/table, not every usable table; multi-row headers, merged layouts, formula evaluation, and cross-document joins are not general capabilities.
3. PPTX is used for **output** via `python-pptx`, but is not an accepted or parsed input format.
4. OCR can recover text and heuristic transaction rows, but does not establish correct semantics. OCR-derived rows are marked for review; field mapping still needs verification.
5. The LLM/tool interface and the platform capability API are separate execution paths. Role-aware platform procedures and the local agent do not yet share a unified task-plan/result/lineage contract.
6. The audit trail is append-only JSONL by application convention, not cryptographically tamper-evident. Some agent code allows bounded Python evaluation; this needs a documented threat model and stronger isolation before processing untrusted prompts in a multi-user service.
7. The project is described as Python `>=3.9`; the active runtime is Python 3.9.6. That compatibility claim should remain a release gate because syntax/runtime compatibility needs testing across the supported range, not just this installation.

These are gaps around the existing system, not reasons to replace it. Preserve the current deterministic engines, platform data model, document readers, agent, and tests while adding shared abstractions and validated stages around them.

## 1. Baseline and runtime

### Environment inspected

| Item | Observed result |
|---|---|
| Python | 3.9.6 (`/Library/Developer/CommandLineTools/usr/bin/python3`) |
| SQLite | 3.51.0; FTS5 virtual table creation succeeded |
| Ollama | 0.40.19; local model `qwen2.5:3b` is installed (reported size 1.9 GB) |
| Local document binaries | `tesseract`, `pdftotext`, `pdftoppm`, and `pdfinfo` are installed |
| Python packages present | `openpyxl 3.1.5`, `python-pptx 1.0.2`, `pyxlsb 1.0.10`, `Pillow 11.3.0`, `xlrd 2.0.2`, `xlsxwriter 3.3.4`, `lxml 6.2.0` among others |
| Python packages absent | `pytest`, `pdfplumber`, `pypdf`, `pandas`, and `rich` are not importable in the active interpreter |

`pyproject.toml` sets `requires-python = ">=3.9"` and declares no core dependencies. The `full` extra and `requirements.txt` list `pdfplumber`, `pypdf`, `pandas`, `openpyxl`, `python-pptx`, `rich`, and `pytest`. The observed runtime has important differences from this declared set. PDF support has CLI and pure-Python fallbacks; lack of `pdfplumber` means the higher-quality table-extraction path is unavailable in this environment. No packages were installed during this audit.

### Test results

Command: `python3 -m unittest discover -s tests -v`  
Result: **Ran 93 tests in 15.232s — OK (skipped=1).** The skipped case is the graceful “Tesseract missing” test because Tesseract is installed. The current tests cover core parser/cleaner/reconciliation/reporting, local OCR and XLSB paths, classifier/confidence, authentication, RBAC/tenant isolation, evidence, workpapers/exceptions, API behavior, and reconciliation regressions/parity.

Command: `python3 -m pytest -q`  
Result: **Not runnable:** `No module named pytest`. This is an environment/dependency mismatch, not a failing assertion. `unittest` directly executed the repository’s suite; no tests were weakened or changed.

### Configuration and persistence

- Agent default is `qwen2.5:3b`, Ollama at `http://localhost:11434` (overridable by `OLLAMA_HOST`), timeout 45 seconds, `num_ctx=4096`, temperature 0.1, and 12 tool-loop steps by default. The platform admin model configuration can override model/context/timeout/max steps.
- Operational state uses local workspace/output directories. Chat sessions are JSON files. The local knowledge store uses `knowledge.sqlite3`; the platform database is `platform.sqlite3`; evidence files are kept under an evidence directory.
- The platform SQLite schema includes organisations, users, auth sessions, engagements and members, tasks, document requests, clarifications, evidence, reconciliation runs, exceptions, workpapers, and system audit logs. Capability grants are initialized in `platform_api.py` as an additional table. Knowledge has separate records, versions, usage logs, and an FTS5 index.
- `PlatformDB.connect()` enables foreign keys. The schema is created with `CREATE TABLE IF NOT EXISTS`; migrations/version tracking were not evident in the inspected initialization path. Schema changes should therefore be treated as explicit migration work, not casual edits.

## 2. Existing implementation inventory

### Agent and knowledge

- `agent/loop.py`: local ReAct loop; sends tool definitions to Ollama, executes returned calls through the registry, appends results to the conversation, and stops after `max_steps`. The automated audit pipeline can run without an LLM.
- `agent/ollama_client.py`: stdlib HTTP client for `/api/tags` and `/api/chat`; extracts native tool calls and includes a JSON-response fallback for small models.
- `agent/harness2_clarity.py`: pre-processes a prompt using known files, heuristics, short experience notes, and RAG sources, then recommends tools/target files and constructs a structured prompt. This is supporting orchestration, not a trained or self-updating model.
- `agent/rag.py`: zero-dependency token/TF-IDF-style retrieval over Markdown/text playbooks plus approved structured knowledge. It uses SQLite FTS5 for structured-record lookup and logs record usage.
- `agent/knowledge.py`: pending/approved/rejected/deprecated lifecycle; general/engagement scope; provenance; duplicate detection; versions; FTS index; and usage records. The tests verify persistence after reopen, approval lifecycle, versioning, duplicate recognition, and scope filtering.
- `agent/sessions.py`: JSON session persistence with event history and LLM messages. It is local-file based rather than a tenant-aware relational conversation store.
- `agent/audit_trail.py`: local JSONL event logging. It supports traceability but has no hash chain, signature, external immutable anchor, or tamper-detection verification in the reviewed implementation.

### Document processing

| Input | What the inspected code does | Limits / distinction |
|---|---|---|
| PDF text | Tries `pdfplumber`, `pypdf`, `pdftotext -layout`, then a basic pure-Python stream extractor; extraction/classification confidence is returned. | `pdfplumber` and `pypdf` are absent in the active runtime. The pure-Python path is explicitly best-effort and not a general PDF parser. |
| Scanned PDF | If text is empty/poor, Poppler renders pages and Tesseract OCRs them; OCR page/word geometry and confidence are retained. | OCR is heuristic and language configuration is English. Runtime depends on local executables. Correctly recognizing a transaction row is distinct from correctly classifying columns or account meaning. |
| Images | `read_image` uses Pillow/Tesseract and shared classification/confidence logic; extensions include common raster formats. | OCR text extraction/classification exists; no general image layout/table understanding is established. |
| XLSX/XLSM | `openpyxl` read-only/value mode; scans first 50 rows for date/amount-like headers, scores worksheets, then chooses one sheet/table. | Does not combine all tables/sheets; header detection is keyword heuristic. Merged cells and multi-row headers are not explicitly reconstructed. `data_only=True` reads cached formula results, not formulas or recalculated values. |
| XLSB | `pyxlsb` reads cell values through an adapter to the common header scan. | No formula calculation; sheet selection remains the same heuristic. |
| XLS | `xlrd` is installed, but inspect `parser.py`’s actual accepted parsing branch before treating `.xls` parsing as functional; the tabular parser’s shown Excel branch is `.xlsx/.xlsm/.xlsb`. Platform upload accepts `.xls`. This is a concrete format-acceptance vs parser-support mismatch to resolve. |
| CSV/TSV | `csv.DictReader`, UTF-8 BOM handling, default delimiter by extension, optional cap. | Assumes a single header row and mostly UTF-8; encoding/delimiter ambiguity and malformed-row policy are limited. |
| JSON/JSONL | Arrays, object records, and a simple wrapper with list-valued records are supported. | Schema inference is first-record based; complex nested financial payloads are not normalized into transaction rows generally. |
| DOCX | Ingest/document intelligence extracts/classifies document text using `python-docx` if available or local package paths. | Acceptance and text extraction are not equivalent to financial table or clause understanding; dependency is not declared in the listed install manifests observed. |
| PPTX input | Not accepted by the platform evidence extension allowlist and not handled in `parse_tabular_file`. | `python-pptx` is present and used by `tools/ppt_reporter.py` for output only. |
| PDF tables / complex layouts | `pdfplumber` table extraction when installed; fallback aligned-text and OCR-position heuristics; source page/table/row metadata on recovered records. | Multi-row headers, split tables, repeated headers, merged cells, footnotes, rotated tables, and cross-page semantic continuation are not generally solved. |

`document_classifier.py` provides phrase/rule classification and explainable matched terms/confidence for supported types. This is useful intake metadata, not a universal document ontology. Cross-document understanding currently comes mainly from the agent’s selected tools and available evidence names; there is no universal linkage graph/model that resolves document entities and relationships with validated lineage.

### Audit tools and financial logic

- `cleaner.py`: normalizes headers, parses common currency/number formats and dates, and reports/removes exact duplicates. Cleaning can change rows; retain source row identifiers and review decisions when extending it.
- `analyzer.py`: dataset profile, duplicate groups, anomaly indicators (including outliers/Benford/weekend/negative), audit sampling, legacy reconciliation, multi-pass reconciliation, and custom matching. Multi-pass reconciliation includes reference, date/amount, amount-only review, grouped/aggregate and corroboration candidates. The regression tests explicitly require uncertain amount-only pairs to stay unmatched and one-row pairs not be mislabeled as grouped aggregates.
- `party_reconciliation.py`: vendor/purchase-register party linking with codes, names, narration matches, and confidence/review state.
- `registry.py`: registers deterministic tools and exposes model-facing schemas; maps datasets to in-memory names; resolves files under the workspace; dispatches parser/cleaner/analyzers/reporters. It includes `run_python_analysis` with restricted builtins, but Python `exec` is still a sensitive execution surface and needs an explicit isolation/authorization threat model.
- `bank_reporter.py`: substantial specialized bank/book workbook generation with reconciled registers, control/summary/query sheets and status annotations. `reporter.py` also creates general Excel/PDF/Markdown/JSON outputs; `ppt_reporter.py` generates PowerPoint output. Avoid duplicating reconciliation math in the reporters; reporters should consume validated engine output.
- `platform/services.py`: evidence ingestion/hash/versioning, deterministic reconciliation service, auto-populated exceptions, manual matching, exception decisions, workpaper lifecycle and exports. Reconciliation validation rejects invalid mappings, same-file sides, and unauthorized manual matches; workpaper approval requires conclusion and no blocking open exceptions.
- `platform_api.py`: authentication, role enforcement, engagement and organisation boundaries, capabilities, evidence upload, reconciliation, exceptions, workpapers, admin/model, and client-portal APIs. The capability catalogue and `/api/portal/run` are deterministic self-service paths distinct from the general agent’s tool registry.

### Current API surface

The HTTP layer composes local routes and platform routes. The inspected platform router includes:

- Auth: `/api/auth/me`, `/api/auth/login`, `/api/auth/logout`.
- Dashboard and engagement/task/request/clarification: `/api/dashboard`, `/api/engagements`, `/api/tasks`, `/api/document-requests`, `/api/clarifications`.
- Evidence: `/api/evidence`, `/api/evidence/upload`, `/api/evidence/{id}`, `/api/evidence/{id}/preview`.
- Procedures: `/api/reconciliation/suggest-mapping`, `/api/reconciliation/run`, run list/detail/export/manual match, `/api/exceptions`, `/api/workpapers` and export.
- Administration: users, organisations, audit logs, health/model configuration, capabilities, templates, methodology.
- Client portal: capabilities, overview, requests, documents, messages, deliverables, activity, check, run, ask, upload.
- Local agent/workspace routes include `/api/chat` (SSE), sessions, uploads, evidence listing, reports/downloads, datasets, knowledge CRUD/version endpoints, and automated audit.

The general `/api/chat` path streams planning/status/tool/result/final/error events. Platform capability APIs provide separate constrained flows; they should not be described as interchangeable with the general chat endpoint without reviewing their authorization and data scope.

### Existing database/entities

The platform relational schema already models organization and engagement boundaries, users/session tokens, tasks, document requests, external/internal clarifications, evidence with SHA-256/version/duplicate metadata, reconciliation run mapping/rules/result JSON, exceptions with decisions/history, workpapers with evidence/result/exception references and versions, and audit events. The knowledge database separately models reusable practices with approval, scope, provenance, versions, and usage. Current strengths are the existence of core audit entities and explicit audit/user boundaries. Weaknesses include JSON blobs for procedure results/history, no schema migration framework visible, and no shared canonical extracted-data/lineage entity tying raw extraction cells through normalized transactions into every report cell.

## 3. Agent intelligence assessment

| Area | Current state | Assessment |
|---|---|---|
| ReAct execution | Iterative tool-calling loop with 12-step default and recorded tool results. | Real agent loop, but no durable resumable job abstraction or per-tool execution budget in the core loop. |
| Tool selection | Ollama tool schemas from `AuditToolRegistry`; Clarity pre-planning and JSON call fallback. | Practical for Qwen 2.5 3B; behavior depends on prompt/model output. Deterministic routing should remain available for high-value procedures. |
| Structured output | Tool calls and tool results are JSON; report workbooks use deterministic result structures. | No universal typed output schema across extracted docs, tasks, and all tools; some tool results are arbitrary dictionaries. |
| Model compatibility | Direct Ollama chat API, Qwen default, temperature/ctx configurable in local/platform settings. | The client sends Ollama-native tool declarations; provider compatibility is local Ollama, not provider-agnostic. No model-quality evaluation harness was identified in tests. |
| Prompt design | Audit system prompt, Clarity prompt augmentation, a small set of playbooks/experience notes. | Good deterministic caution is represented in selected prompts; prompt-injection resilience and source quoting are not a substitute for API/tool permissions. |
| Error recovery | Ollama exceptions, max-step fallback, parser fallbacks, SSE error path. | Recovery is mostly fail/fallback, not checkpoint/retry with idempotency. Tool side effects and retries need explicit idempotency rules. |
| Tool permissions | Workspace path resolution and platform role checks exist; platform routes enforce capabilities and engagement scope. | Audit the boundary between standalone `/api/chat` and role-scoped routes before enabling multi-tenant tools. `run_python_analysis` and file/report operations deserve narrow permissions and resource limits. |
| Memory / knowledge | Session history, Markdown legacy RAG, pending/approved structured knowledge, FTS5 versions/usage. | Persistent knowledge lifecycle exists. Retrieval is lexical and small-scale; no embeddings/vector store, effectiveness scoring, source citation contract, or automated controlled learning loop. |
| Audit trail | JSONL tool/action events plus relational platform event table. | Useful trace, not tamper-evident. Cross-file/database atomicity and linkage among chat, source hash, tool input/output, result, workpaper, and exported artifacts are incomplete. |

## 4. Financial/audit controls assessment

- **Reconciliation:** existing multi-pass deterministic engine and specialized report; regression tests cover blank reference handling, amount-only review-only treatment, no spurious single-row group candidate, bank debit/credit suffix detection, one-to-one uniqueness, mapping hard stops, client/auditor engine parity, and exact sample results. Keep these expected results stable unless a documented accounting rule and fixtures justify a change.
- **Matching risk:** fuzzy/narration similarity and grouped-total candidates are recommendations, not audit conclusions. Retain a distinction between automatically matched, candidate/review, mismatch, and unmatched. Never silently promote a weak similarity into a confirmed match.
- **Financial arithmetic:** deterministic Python calculations are used. Amount normalization tolerances, debit/credit sign conventions, currency/rounding, opening/closing balance controls, duplicate reversal handling, and overflow/precision must be explicit at task and dataset level. Float usage in stored result fields merits review for currency precision; use Decimal where the audit requirement calls for exact decimal arithmetic.
- **Duplicate/anomaly:** deterministic heuristics/statistics exist; results flag risks and do not establish fraud. Benford/anomaly interpretation depends on sample suitability and should disclose thresholds and population.
- **Sampling:** deterministic sampling exists, but reproducibility should record seed/method/population hash and population exclusions in the result lineage.
- **Workpapers / exceptions:** explicit lifecycle and human review controls exist; client cannot approve findings/workpapers or alter decisions per tests. Keep human approval separate from model output.
- **Evidence lineage:** evidence ingestion stores original file hash/version and provenance; reconciliation results reference evidence IDs, and workpapers carry evidence IDs. Improve lineage to transaction/cell/page coordinates and export sheet/cell references; current PDF parsers retain source coordinates for some recovered rows but not uniformly across all parsers.

## 5. Architecture assessment and risk register

| Priority | Finding | Why it matters |
|---|---|---|
| P0 | Model/tool permission boundary must be reviewed across standalone agent and platform HTTP surfaces. | Local model tool calls can cause file reads, analysis, and output generation; tenant isolation must be enforced below the UI and before any multi-user exposure. |
| P0 | Document acceptance is not the same as successful semantic extraction. `.xls` is accepted in platform validation but the tabular parser path reviewed does not show an `.xls` reader branch; PPTX is output-only. | Prevents successful ingestion from being mistaken for usable evidence. Require explicit parser status and validation result. |
| P1 | Heterogeneous parser dictionaries and tool-specific argument/result shapes. | Makes universal task planning, validation, traceability, and new formats expensive and error-prone. |
| P1 | Local tool loop and platform capability/service path duplicate orchestration concepts. | Engine settings can drift; tests already guard client/auditor reconciliation parity. Centralize procedure specification and validated execution rather than duplicate algorithms. |
| P1 | SQLite JSON result blobs and no visible migration/version framework. | Harder evolution/querying, explicit data migration, report lineage, and reproducible reruns. Preserve schemas until migrations are designed and tested. |
| P1 | JSONL audit log has no integrity verification. | A local file can be edited or truncated without detection; unsuitable as sole evidence of integrity. |
| P1 | Formula values depend on saved workbook caches; no spreadsheet calculation engine is invoked. | `openpyxl data_only=True` returns cached formula values and does not calculate formulas. Do not promise computed formula results. |
| P1 | PDF/OCR/table reading relies on optional packages and external binaries. | The current environment has OCR/Poppler, but not Python PDF packages; installs differ between developer machines. Health checks should report degraded extraction modes. |
| P2 | Work for large evidence files materializes XLSB/Excel sheet rows and datasets in memory. | Memory/time can grow with workbook size; use streaming/chunking and resource caps before large-scale use. |
| P2 | Similar but separate reporters and procedure-specific code. | Keep math in engine, reporting in format adapters; map current bank reporter/reporters to one shared result contract. |
| P2 | `requirements.txt` includes optional breadth while `pyproject` core dependencies are empty. | Reproducibility and installation expectations are unclear; distinguish minimal local install from enhanced PDF/OCR/document extras. |

Potential unnecessary components: no clear unused vendor folder dependency was established from the read-only inspection, so no component is recommended for removal. `vendor/` must be mapped to imports/build use before any removal is considered.

## 6. Keep / improve / refactor / remove / build matrix

| Action | Existing components / work |
|---|---|
| **Keep** | Local Ollama/Qwen path; deterministic analyzer and party reconciliation; current regression tests; evidence hashing/versioning; platform RBAC/tenant isolation; exception/workpaper approval gates; SQLite + FTS5; report generators; source page/row metadata. |
| **Improve** | Dependency health reporting; XLS/PPTX support claims; workbook formula/cache handling; parser confidence and validation; OCR/table review; financial `Decimal` policy; resource/time limits; log integrity; tool allowlist and input path controls. |
| **Refactor incrementally** | Introduce typed canonical document/extraction/procedure contracts around parser outputs; centralize procedure metadata/settings shared by tool registry and platform APIs; separate orchestration, procedure execution, validation, and rendering. Do not rewrite the current engines. |
| **Remove** | Nothing on current evidence. No component has been shown to be dead or unnecessary. |
| **Build** | Universal ingestion job; document structure detector; canonical records/lineage; multimodal extraction adapters; cross-document relationship graph; task planner constrained to procedure catalogue; independent validation/reconciliation control layer; reproducibility and quality evaluation harness. |

## 7. Recommended Universal Audit Intelligence architecture

Use a staged, inspectable pipeline. Keep each stage local and persist its input/output references.

1. **Universal ingestion:** retain original file, checksum, format, source, engagement, upload time, parser version, and processing status; route by content signature as well as extension.
2. **Multimodal extraction:** format-specific adapters for PDF text/tables/OCR, images, spreadsheet sheets/cells/formulas, DOCX/PPTX text/tables, and delimited/nested data. Capture extraction engine/version/confidence and bounded page/sheet/row spans.
3. **Structure detection:** detect document type, tables, header bands, repeated headers, merged regions, periods, currency/units, and candidate sections. Store alternate structure hypotheses and confidence rather than silently selecting a structure.
4. **Financial extraction:** emit typed candidates for transactions, parties, dates, references, amounts, debit/credit, balances, tax, and control totals. Keep source cell/page coordinates and original values alongside parsed values.
5. **Canonical normalization:** normalize into versioned schemas (e.g., transaction, ledger posting, invoice, party, balance) with currency/precision, locale/date, sign convention, and provenance. Preserve raw values and reversible transformations.
6. **AI classification and reasoning:** use local Qwen for document labeling, schema mapping proposals, and question interpretation. Require structured output against schemas and distinguish model suggestions from parser facts and deterministic calculations.
7. **Cross-document understanding:** link entities and transactions using explicit signals (IDs, references, dates, amounts, party codes/names), probabilistic candidates, and review state. Store graph edges with evidence and confidence; no automatic conclusion based on amount-only coincidence.
8. **Audit task planning:** translate natural-language request into a typed plan from an allowlisted procedure catalogue. Resolve required evidence and request missing data; require user confirmation where source order/mapping materially changes results.
9. **Deterministic procedure execution:** call existing analyzer, reconciliation, party-link, duplicate, sampling, and reporting code through stable adapters. Record exact engine version, settings, hashes, inputs, mappings, and run ID.
10. **Independent validation:** run control totals, row-count reconciliation, debit/credit sign checks, one-to-one constraints, duplicate match prevention, balance arithmetic, confidence thresholds, and consistency checks independent of the LLM. Hard-stop invalid mappings and failed controls.
11. **Evidence lineage:** persist links from output fields/exception/workpaper conclusions to run IDs, source evidence hashes, rows/cells/pages, and transformations. Integrity-protect logs using chained hashes and periodic signed checkpoints, with key handling documented.
12. **Professional deliverables:** adapt validated run objects into existing XLSX/PDF/PPTX reporters. Every exported figure should link to a result/evidence reference, include review state and method/settings, and separate confirmed results from candidates/queries.

SQLite remains appropriate for a local-first single-user or modest local deployment. Use WAL, transaction boundaries, query indexes, busy/backup policy, and carefully tested migrations before growing concurrency. Do not add cloud services or paid APIs; Ollama and open-source parsers remain the inference/extraction layer. Apple Silicon should be validated with a pinned local install and the same model/runtime health checks.

## 8. Phased roadmap and exact priorities

### Phase 0 — reproducible baseline and safety boundaries

1. Pin supported Python versions and define minimal vs enhanced dependency sets. Add a no-install health report that lists which PDF/OCR/spreadsheet readers are active.
2. Build a parser capability matrix from representative fixtures: extension accepted, parser available, extraction result, confidence, and review state. Resolve `.xls` mismatch; explicitly label PPTX input unsupported until it is implemented.
3. Document and test path, tool, role, tenant, CPU/time/memory, and `run_python_analysis` boundaries. Confirm all platform chat/execution routes are scoped as intended.
4. Preserve all 93 current test assertions as baseline. Keep the regression/parity tests mandatory.

### Phase 1 — canonical extraction and evidence lineage

1. Add typed `DocumentReadResult`, `Table`, `FieldCandidate`, and `SourceLocation` contracts beside existing parser outputs; adapt existing readers rather than replacing them.
2. Preserve sheet names, source row/cell, formula, cached value, number format, merged/header-region metadata, and parser version. Add `Decimal` amount normalization and explicit locale/currency policy.
3. Normalize CSV/XLSX/XLSB/PDF-OCR records into a versioned transaction schema while retaining raw values and transformation provenance.
4. Add independent validation summaries and structured “review required” reasons; never treat readable/accepted as validated.
5. Add fixtures for multi-sheet workbooks, multi-row headers, merged cells, formula cache/missing cache, scanned images/PDFs, repeated PDF table headers, and misaligned columns.

### Phase 2 — universal planning and bounded execution

1. Create a typed task-plan schema that maps asks to existing allowlisted procedures and declared inputs/outputs/permissions.
2. Route both local agent and platform capability execution through shared procedure specifications/settings, keeping authorization at the API/service layer.
3. Add per-step idempotency, cancellation, timeout/resource limits, failure/resume state, and structured errors. Avoid model-generated executable code where an existing deterministic tool fits.
4. Add model evaluation fixtures for tool selection, schema mapping, abstention, and prompt injection; run with Ollama locally and assert deterministic outputs independently.

### Phase 3 — cross-document intelligence and reviewable outcomes

1. Add relation candidates across evidence using reference/date/amount/party/account signals with confidence and provenance.
2. Expand reconciliation and AP/party workflows through existing engines; keep weak pairs in query/review buckets and preserve one-to-one constraints.
3. Create independent validation and exception reconciliation checks; ensure reruns reproduce results from evidence hashes and stored settings.
4. Link workpaper rows/summary controls to run/evidence coordinates, then improve existing XLSX/PDF/PPTX renderers from this contract.

### Phase 4 — operational hardening

1. Add SQLite migrations, backups/restore verification, WAL/concurrency tests, retention, and storage quotas.
2. Add tamper-evident audit-event chaining/checkpoints and integrity verification.
3. Run performance fixtures for large workbook/PDF/image batches and define bounded streaming/worker behavior.
4. Expand role/tenant isolation tests to the agent, file downloads, generated reports, knowledge scopes, and exported artifacts.

## 9. Immediate implementation order

1. **P0:** confirm tenant-aware authorization for every agent/tool route; constrain local file access and Python execution.
2. **P0:** align extension allowlists with actual parser branches and surface parser status separately from upload acceptance.
3. **P1:** define canonical extraction and source-location contracts; adapt readers without replacing them.
4. **P1:** centralize reconciliation settings and tool metadata so all pathways share the same deterministic engine contract.
5. **P1:** add independent validation, exact arithmetic policy, and stable lineage from evidence hash to deliverable figures.
6. **P2:** add unfamiliar-document structure hypotheses, cross-document links, and improved OCR/table review.
7. **P2:** harden versioned SQLite operations, audit log integrity, resource limits, and reproducibility.

## Files inspected

All Python files requested in the agent, tools, platform, and HTTP layers were reviewed at implementation level; all five files under `tests/` were enumerated and inspected. The active environment and package manifests were queried directly. No application behavior is inferred from the UI alone.

## Chat Workspace Backend Alignment Snapshot — pre-Stage 1

Checked the backend against the chat-workspace spec (the free-form chat where a
user tells the AI what to do, uploads files, and downloads results). This is a
**backend report** — no UI was changed; the UI is a separate workstream.

Legend: ✅ supported now · 🟡 supported after a backend change made in this pass ·
⬜ belongs to the UI (noted for the UI workstream).

---

## 1. Free-form chat ("like you and me, tell the AI what to do")

| Need | Status | Where |
|---|---|---|
| Stream a chat turn to the local model | ✅ | `POST /api/chat` (SSE: `clarity`, `status`, `tool_start`, `tool_result`, `final`, `error`) |
| Attach files to the turn | ✅ | `/api/chat` accepts `attached_files: [...]` |
| The agent can actually *do* things (not just talk) | ✅ | Tool registry: `read_pdf`, `classify_document`, `parse_tabular_file`, `clean_dataset`, `multi_pass_reconcile`, `detect_duplicates`, `detect_anomalies`, `audit_sample`, `profile_dataset`, `generate_excel_workpaper`, … |
| Conversation history | ✅ | `/api/sessions`, `/api/session?id=`, `/api/sessions/new`, `/api/sessions/delete` |

The chat is genuinely free-form at the backend: the model chooses tools. Nothing
forces it down a fixed path.

## 2. Upload files: pdf, xlsx, **xlsb**, docx, csv (+ images)

| Format | Status | Notes |
|---|---|---|
| csv, tsv, json, jsonl, txt | ✅ | parsed by `parse_tabular_file` |
| xlsx, xls, xlsm | ✅ | openpyxl |
| **xlsb** (Excel binary) | 🟡 **added** | now parsed via `pyxlsb` (installed). A tiny view adapter runs it through the same header-detection as xlsx. Clean error if the lib is ever missing. |
| pdf | ✅ | `read_pdf`, multi-engine + OCR fallback |
| docx | ✅ | text extracted; now also **document-type classified** |
| **png, jpg, jpeg, tiff, bmp, webp** | 🟡 **added** | accepted and OCR'd (see §3) |

Accepted-extension lists were widened in the two **backend** enforcement points:
`platform_api.ACCEPTED_EXTENSIONS` and `services.ALLOWED_EXTENSIONS`.
⬜ The matching frontend constant `ACCEPTED` in `index.html` must gain the same
entries (`xlsb`, `png`, `jpg`, `jpeg`, `tiff`, `bmp`, `webp`) or the UI will
reject them before they reach the backend — one data line, for the UI workstream.

## 3. OCR scanned PDFs **and images**

| Need | Status | Notes |
|---|---|---|
| OCR scanned (image-only) PDFs | ✅ | `read_pdf` detects low/empty text, renders pages with Poppler, runs Tesseract, keeps the more confident read |
| OCR scanned **images** | 🟡 **added** | `read_image()` runs Tesseract directly on png/jpg/tiff/bmp/webp; `read_document()` dispatches by extension |
| Reading order correct (not word-jumbled) | ✅ | words grouped by (block, paragraph, line) + position |
| A confidence score on the read | ✅ | `extraction_confidence` (OCR word-confidence for scans, text-quality for native) + `overall_confidence` |
| Auto-identify the document | ✅ | `document_type` / `document_label` / `document_type_confidence` on every read (18 types: bank statement, rent/loan/other agreements, invoice, payslip, trial balance, GST, …) |

Local OCR stack confirmed present: `tesseract`, `pdftoppm`, `pdftotext`,
`pdfinfo` (Homebrew). A scanned invoice **image** was read and identified as
*Invoice / tax invoice* at 91% in testing.

Every uploaded pdf / image / docx is now classified at **ingest time** and the
type is stored on the evidence record (`metadata.document_label`, confidence,
`ocr_used`), so the chat and register can show "what this file is" without a
re-read.

## 4. Use the full workspace / all the capabilities

| Need | Status | Where |
|---|---|---|
| The full set of audit engines in chat | ✅ | registry tools (above) available to `/api/chat` |
| Capabilities are a real, grantable concept | ✅ | `CAPABILITIES` registry; `/api/portal/capabilities` (what this account holds), `/api/admin/capabilities` (catalogue) |
| Run a capability directly | ✅ | `/api/portal/run` (reconciliation, duplicates, anomalies, profiling, sampling, document_extraction) |
| Route a plain-language ask to a capability | ✅ | `/api/portal/ask` |

⬜ The **capability-selector dropdown at the composer bottom-right** is UI. The
backend already exposes the list to populate it (`/api/portal/capabilities` for a
client, full `CAPABILITIES` for an auditor) and already enforces the choice
server-side.

## 5. A "Files" dropdown collecting downloadable outputs

| Need | Status | Where |
|---|---|---|
| List everything generated for download | ✅ | `GET /api/reports` → `{reports: [filenames]}` (xlsx, pdf, md, pptx, …) |
| Download one | ✅ | `GET /api/download?name=<file>` (attachment, no path traversal) |
| Preview markdown | ✅ | `GET /api/report?name=` |
| Per-run download links in chat | ✅ | `tool_result` SSE events carry `preview.data.download_url` / `excel_workpaper.download_url` |

⬜ The **Files dropdown on the right** is UI; it is fully backed by
`/api/reports` + `/api/download`. The extension in each filename is enough for
the UI to show the right icon (xlsx/pdf/docx/png…).

## 6. File-type logos on upload & download

⬜ Purely UI. The backend already provides what the UI needs to pick an icon:
every file carries its extension (download list + evidence `extension` field),
and uploaded evidence additionally carries `document_label` so the UI can show,
e.g., a PDF icon **and** "Bank statement".

---

## Backend fixes made in this pass

1. `parser.py` — `.xlsb` parsing via `pyxlsb` with an openpyxl-compatible view adapter.
2. `pdf_reader.py` — `read_image()` (direct image OCR), `read_document()` dispatcher, shared OCR/finalise helpers so PDF and image reads can't drift.
3. `services.py` — ingest now OCR+classifies images, classifies docx, parses xlsb; `ALLOWED_EXTENSIONS` widened; upload limit aligned to **40 MB** (was 25 MB — a 25–40 MB file previously passed the API check then failed at the service).
4. `platform_api.py` — `ACCEPTED_EXTENSIONS` widened; `/api/portal/check` reads & identifies images, not just PDFs.
5. `registry.py` — `read_pdf` / `classify_document` tools now read images too (via `read_document`).

## The one thing the UI workstream must sync

`index.html` → `const ACCEPTED` must add: `xlsb, png, jpg, jpeg, tiff, bmp, webp`.
Without it the UI blocks these before upload. Everything else above is live in the
backend. **93 tests pass** (1 skipped: the no-Tesseract path, since Tesseract is installed).

## Backend Stage 1 Implementation — current

**Scope:** Targeted backend security and upload/parser reliability work. No frontend changes, database schema changes, reconciliation calculation changes, package installations, or cloud/API dependencies were introduced.

## Summary

The existing platform routes already applied authentication and engagement checks in most first-party workflows. The security gap was the older local-workspace API: when `PlatformAPI` did not claim a route, the HTTP server fell through to global evidence, reports, sessions, uploads, file deletion, workspace changes, auto-audit, and agent chat without a platform-role check. The agent tool registry also accepted arbitrary existing filesystem paths and ran model-supplied Python with `exec` and a restricted builtins dictionary. That dictionary was not a Python sandbox.

Stage 1 adds a platform-mode authorization boundary around the legacy global routes, constrains agent file tools, validates analysis code against a restricted AST, and enforces engagement ownership inside evidence/reconciliation/workpaper/exception service methods. Upload processing now reports parser failures truthfully, `.xls` uses optional `xlrd`, `.jsonl` is consistent across upload and parsing, and `.txt` is extracted as text rather than silently appearing parsed without content.

## Baseline and verification

- Runtime used: **Python 3.9.6**.
- Baseline before edits: `python3 -m unittest discover -s tests -v` — **93 tests, 0 failures, 1 skipped**.
- Final verification after edits: `python3 -m unittest discover -s tests -v` — **102 tests, 0 failures, 1 skipped**.
- Targeted Stage 1 regressions: **9 tests passed**.
- Python compilation check: `python3 -m py_compile` on changed Python modules and tests passed.
- The skipped test remains the existing Tesseract-missing-path test; this runtime has Tesseract available, so that fallback path is not exercised.

## Confirmed findings and fixes

### 1. Legacy HTTP routes bypassed platform authorization

**Confirmed:** `PlatformAPI.handle()` intentionally returns `None` for legacy routes. The server then served global `/api/evidence`, `/api/reports`, `/api/report`, `/api/download`, `/api/trail`, `/api/dataset`, `/api/session(s)`, and workspace/file mutation routes without authenticating the requester. `/api/chat` only checked a role when the caller supplied an engagement ID; a request without one could use the shared local agent/session.

**Fixed:** In platform mode, legacy routes that expose or mutate the process-wide workspace now require an authenticated `ADMIN`. Shared knowledge routes require an authenticated `ADMIN` or `AUDITOR`. Authentication failure returns 401 and role failure returns 403. Platform mode continues to serve scoped auditor and client workflows through their existing routes. Standalone local mode (`PlatformAPI` unavailable/disabled) remains unchanged. Regression tests cover unauthenticated, client, auditor, and admin access.

**Operational note:** The legacy `/api/chat` and other global-workspace routes are admin-only in platform mode because they use process-wide files, datasets, and session history rather than engagement-isolated state. Scoped audit and client capability routes remain available through `PlatformAPI`.

### 2. Agent file access escaped the configured workspace

**Confirmed:** `AuditToolRegistry._resolve_path()` accepted any existing absolute path. A model tool call could therefore direct a parser/OCR tool at files outside the configured workspace.

**Fixed:** Ordinary model paths now resolve only inside the configured workspace, including protection against symlinks resolving outside it. Explicit server-created evidence aliases are accepted for attached engagement evidence. The `collect_evidence` tool is also restricted to the configured workspace. The deterministic automated-audit entry point now sets its input directory as that run's workspace so its established behavior continues to work.

### 3. Restricted `exec` was not a Python sandbox

**Confirmed:** `run_python_analysis` used Python `exec` with a curated `__builtins__` mapping. Python object introspection can escape such mappings and reach execution primitives.

**Fixed:** Analysis source is parsed and checked against an explicit AST allowlist. Imports, definitions, private/dunder attributes, unapproved calls, dataset/object-member assignment, and unsupported syntax are rejected. The exposed `range()` is capped at 20,000 iterations; source length and AST size are bounded. The existing data-analysis feature and safe operations such as `sum(row['amount'] for row in datasets['sample'])` continue to work.

**Limit:** This is a reduced Python analysis language, not a separate operating-system process with a hard CPU/memory deadline. Treat untrusted arbitrary code execution as out of scope; if the tool is expanded, run it in a separately constrained process.

### 4. Service methods did not consistently enforce tenant and role boundaries

**Confirmed:** HTTP routes checked access before calling services, but direct service calls such as evidence lookup/listing or reconciliation with evidence from another engagement did not carry or validate the user.

**Fixed:** Evidence ingestion, lookup, listing, preview, and record loading now require a user and check engagement access in the service. `ReconciliationService` checks the user's engagement access, audit-team role, and source/supporting-evidence engagement ownership before processing. Workpaper read/list/create/transition/export and exception list/update methods now enforce engagement access and applicable role/release rules at the service boundary. The service regression tests prove cross-organisation and draft-workpaper restrictions.

### 5. Client report download path used the global report endpoint

**Confirmed:** Self-service client report exports were written into the global output directory and returned `/api/download`, a global route that cannot safely be exposed to tenant users.

**Fixed:** New client exports are written under `client_outputs/<org_id>` and use `/api/portal/download`. The portal download route validates the basename and resolved organization directory. Cross-organization downloads are not found. Existing global reports and evidence were not moved or deleted.

### 6. Upload format mismatch and false-success processing status

**Confirmed:** The upload allowlists disagreed: `.jsonl` and `.txt` were accepted by the HTTP layer but rejected by the evidence service, while `.xls` was accepted by both but not parsed by the tabular parser. PDF/image/DOCX extraction errors or empty extraction could leave a record marked `PARSED`.

**Fixed:** The HTTP and service allowlists now agree. `.xls` is parsed through optional `xlrd`; `.jsonl` follows the existing JSONL parser; `.txt` is UTF-8 extracted and classified as document text. Empty or failed PDF/OCR/DOCX/text extraction and parser errors result in `FAILED` with a useful `validation_error`. Invalid files with supported-looking extensions are stored with a failed status, not marked parsed. PPTX remains unsupported as input and is explicitly rejected; it remains an output format.

**Dependency note:** No packages were installed or added. The active runtime has `xlrd`, `openpyxl`, and `pyxlsb` available. `xlrd` is optional and is not declared in the project dependencies; on a runtime without it, `.xls` produces an explicit failed processing status with an explanatory parser error. Existing dependency manifests were left unchanged.

## Upload and parser capability inventory

| Accepted extension | Current ingestion behavior | Limitations |
|---|---|---|
| `.xlsx` | Openpyxl tabular extraction | Formula results depend on cached values (`data_only=True`). |
| `.xlsb` | Existing pyxlsb adapter and shared table/header detection | pyxlsb is an optional runtime dependency, not mandatory in the minimal install. |
| `.xls` | xlrd adapter feeding the shared table/header detection | Requires optional xlrd; no valid legacy XLS fixture/writer was available for an end-to-end test in this repository. Invalid/mislabeled XLS is tested and fails explicitly. |
| `.csv`, `.tsv` | DictReader-based structured parsing | Delimiter/header assumptions remain; complex irregular tables need review. |
| `.json`, `.jsonl` | JSON array/object and JSONL record parsing | JSON object wrapper selection remains heuristic. |
| `.pdf` | Existing PDF text/table/OCR pipeline | Extraction depends on local system tools/libraries. Layout and OCR confidence still require human review. |
| `.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`, `.bmp`, `.webp` | Existing image OCR/classification path | OCR output is not guaranteed to be correct; failures now surface as `FAILED`. |
| `.docx` | Existing stdlib paragraph-text extraction and classification | Does not extract embedded images or Word tables as structured rows. |
| `.txt` | UTF-8 text extraction and classification | Readable document text, not a tabular dataset; tabular parser returns an explicit error. |
| `.pptx` | Not accepted as input | Existing PPTX generation is output-only. |

## Current architecture and unchanged behavior

- The local-first Python server and Ollama integration remain in place. Model configuration and agent framework were not replaced.
- Existing platform API, authentication, RBAC, engagements, evidence, reconciliation, exceptions, workpapers, client portal, reporters, and tool definitions were preserved.
- No SQLite schema or migration was needed.
- No financial calculation or reconciliation pass was altered. Existing reconciliation regression expectations passed unchanged.
- No frontend HTML/CSS/JavaScript was edited. An `index.html` modification was already present in the working tree at task start; it was left untouched.

## Files changed

- `audit_agent/web/server.py`
- `audit_agent/web/platform_api.py`
- `audit_agent/platform/services.py`
- `audit_agent/tools/registry.py`
- `audit_agent/tools/parser.py`
- `audit_agent/agent/loop.py`
- `tests/test_stage1_security.py` (new)
- `tests/test_platform_api.py`
- `tests/test_platform_phase3.py`
- `tests/test_audit_agent.py`
- `BACKEND_STAGE1_REPORT.md` (this report)

Pre-edit copies were placed in `.stage1-backup-20261201/`. The backup folder is intentionally retained; it is not application data.

## Frontend integration notes for Antigravity

- Client capability export responses now return `/api/portal/download?name=...`; the UI should use the returned URL. Do not route client downloads through `/api/download`.
- In platform mode, legacy process-wide routes (`/api/chat`, workspace changes, global evidence/reports/sessions, local upload/delete, and auto-audit) are administrator-only. Auditor/client views should continue using engagement-scoped platform routes and `/api/portal/*`.
- No static frontend files were modified in this stage.

## Issues not addressed in this stage

- No valid legacy `.xls` sample was available to test successful old-format workbook parsing end to end. The parser path is implemented using the installed optional xlrd module; format-invalid `.xls` and false-success behavior are covered.
- OCR and PDF extraction quality varies by document layout and local system-tool availability. Text/table extraction still needs review for scanned, rotated, low-resolution, and complex multi-column evidence.
- DOCX tables, embedded images, PPTX input, image-to-table semantic mapping, multi-document relationship reasoning, and unfamiliar-layout recovery are not implemented by this security/upload pass.
- Formula cells are read from cached workbook values; GenesisAI does not calculate spreadsheet formulas itself.
- The local audit-tool sandbox does not impose an OS-level process timeout or memory quota.
- No changes were made to frontend upload extensions or UI behavior; the backend now returns explicit status for formats it accepts.

## Commands

Start the local server as before, for example:

```bash
python3 -m audit_agent.web.server
```

Run the complete regression suite:

```bash
python3 -m unittest discover -s tests -v
```

Run the focused Stage 1 regressions:

```bash
python3 -m unittest tests.test_stage1_security -v
```

## Focused Stage 1 Integration Verification — 1 December 2026

**Scope:** Read-only integration review requested after Stage 1. No source files, tests, frontend files, schemas, or financial logic were changed during this review. The checks below used temporary SQLite/output directories and test evidence.

### Results by question

#### 1. Can an authenticated AUDITOR run the platform procedure with a valid engagement?

**Yes.** An authenticated auditor assigned to the engagement successfully ran `POST /api/reconciliation/run` with a valid `engagement_id` and two evidence IDs; response was **201 Created**. An ADMIN ran the same scoped procedure successfully (**201**). A CLIENT calling the audit-team procedure endpoint was rejected (**403**).

#### 2. Does an AUDITOR receive 403 from `POST /api/chat`?

**Yes.** The actual HTTP server returned **403** for an authenticated AUDITOR and also for a CLIENT. The response is produced by `server.py`'s `_authorize_local_fallback`: `/api/chat` is treated as a process-wide legacy workspace route and is ADMIN-only in platform mode. An ADMIN passed that role gate; the empty-prompt probe then returned **400**, before any model turn ran.

This is a real usability limitation for auditors who expect to use chat. Do not remove the ADMIN-only gate from the legacy endpoint: its state includes global workspace files, shared datasets, and shared chat sessions. The safe direction is a separate engagement-scoped assistant endpoint, for example `POST /api/engagements/{engagement_id}/assistant/turn`, which:

- authenticates the caller and permits only ADMIN/AUDITOR;
- verifies the caller's membership/access to that engagement on every turn;
- restricts attachments and tool file aliases to evidence IDs belonging to that engagement;
- uses a session namespace isolated by user and engagement, rather than the process-wide session;
- avoids exposing global workspace/session/report APIs through the turn handler; and
- returns the existing SSE event shape if the UI requires streaming.

The existing scoped `/api/reconciliation/run` remains the working deterministic procedure route. No new chat route was implemented in this review.

#### 3. Are user arguments supplied at modified service call sites?

A repository-wide Python call-site search found the required `user` argument supplied at each production call to the modified methods:

- `EvidenceService.get_evidence`, `list_evidence`, `load_records`, and `preview_evidence` are called with the authenticated user by `platform_api.py`, or with the propagated user by `EvidenceService`/`ReconciliationService` internals.
- `WorkpaperService.get_workpaper`, `list_workpapers`, and `export_workpaper` are called with the authenticated user by the platform API or propagated user by the service's own create/transition/list/export methods.
- Test call sites also supply a user.

One defensive weakness remains in `server.py`: `_stream_agent_turn` calls `list_evidence(engagement_id, platform_user or {})`. The HTTP path currently passes the authenticated user before it can reach the worker, but a future/internal caller that supplies an engagement ID without `platform_user` would pass an empty dictionary and fail inside authorization with a `KeyError`, rather than a deliberate 401/403. Recommended follow-up: require a user for platform engagement turns and reject a missing user before starting the worker.

#### 4. Does client report generation use the scoped download URL, and are cross-organisation downloads rejected?

**Yes for the reconciliation capability.** In a temporary platform database, the Acme client was granted `reconciliation` and `workpaper_export`, uploaded/selected its own two CSV evidence records, and ran `POST /api/portal/run` with `export: true`.

- Run result: **200**.
- Returned URL: `/api/portal/download?name=bank_and_book_reconciliation_acme_manufacturing_20261130_195941.xlsx` (filename is generated dynamically).
- Download by the same organisation: returned a valid `FileResponse` for an existing file.
- Download attempt by the Globex client using the same name: **404 Not Found**.

**A separate client profiling/export path fails.** With the default client profiling capability and export requested, `POST /api/portal/run` returned **400** with `unhashable type: 'slice'` and no download URL. `profile_dataset()` returns `columns` as a dictionary, while `_portal_run()` slices it as `(res.get("columns") or [])[:60]`. Recommended minimal fix: iterate over `list((res.get("columns") or {}).keys())[:60]` (or otherwise render the dictionary's keys) and add a regression test asserting the exported profiling response includes `/api/portal/download`. This issue was observed and not changed in this review.

#### 5–6. Do role checks differ correctly, and can an auditor reach another organisation's records?

Role checks were tested separately:

| Check | ADMIN | AUDITOR | CLIENT |
|---|---:|---:|---:|
| Global legacy `GET /api/evidence` in platform mode | 200 | 403 | 403 |
| `POST /api/reconciliation/run` for an assigned engagement and valid sources | 201 | 201 | 403 |
| Legacy `POST /api/chat` | Passed role gate; empty prompt returned 400 | 403 | 403 |

For cross-organisation checks, the seeded demo AUDITOR is assigned to both demo engagements, so that account is expected to access evidence/workpapers in both. To verify tenant enforcement rather than mistake assignment for a leak, a temporary auditor assigned only to Acme was tested against Globex evidence/workpapers:

- Direct `EvidenceService.get_evidence`: raised `PermissionError`.
- Scoped evidence list API: **403**.
- Direct `WorkpaperService.get_workpaper`: raised `PermissionError`.
- Workpaper detail API: **403**.

Therefore the current rule is engagement assignment, not a permanent auditor-to-organisation lock: an auditor can access an organisation's records only through engagements they are authorized to access. If the intended policy is stricter organisation-level auditor assignment, that would require a separate requirement and authorization model.

### Exact commands and test results

Full suite command, run during this review:

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 102 tests in 17.606s — OK (skipped=1).** The skipped test is the existing graceful no-Tesseract path, which does not run because Tesseract is installed in this environment.

Focused Stage 1 regression command:

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result: **Ran 9 tests in 4.066s — OK.**

Additional focused integration checks were run with temporary inline Python probes using `PlatformAPI.handle()` and a local `ThreadingHTTPServer` from `make_handler()`. These covered the role table, a successful ADMIN and AUDITOR reconciliation, denied CLIENT reconciliation, actual HTTP chat status codes, client reconciliation export URL, same-organisation download, cross-organisation download, and cross-engagement evidence/workpaper access. Results are recorded in sections 1–6 above. The client profiling/export probe is the single observed integration failure described in section 4.

### Recommended follow-up order

1. Add a secure engagement-scoped assistant endpoint with isolated user/engagement sessions; keep the legacy global `/api/chat` ADMIN-only.
2. Fix the client profiling `columns` dictionary slicing and test that its export response returns the scoped download URL.
3. Make `platform_user` mandatory for `_stream_agent_turn` whenever an engagement ID is present, rather than substituting `{}`.
4. Keep assignment-aware cross-organisation tests: test both a multi-engagement auditor (allowed) and an auditor not assigned to the target engagement (denied).

## Stage 1 Integration Defect Fixes — 1 December 2026

This follow-up supersedes the earlier open findings above for client profiling/export and the missing engagement-user guard. It does not implement a new assistant route.

### Files changed for this follow-up

- `audit_agent/web/platform_api.py` — profiling now renders column names from the analyzer's dictionary-shaped `columns`, while retaining the response's existing `detail.rows: [{"column": ...}]` structure and supporting list/tuple values defensively.
- `audit_agent/web/server.py` — engagement turns now require a live active ADMIN user and engagement access before touching scoped evidence; the HTTP route repeats those checks before sending SSE headers or starting the worker. The empty-dictionary fallback has been removed.
- `tests/test_stage1_security.py` — added end-to-end profiling export/download scope regression, explicit ADMIN/AUDITOR/CLIENT legacy chat authorization checks, and a missing engagement-user-context regression.
- `.stage1-backup-20261201/test_stage1_security.py` — pre-edit backup of the test file.
- `BACKEND_REPORTS.md` — this consolidated follow-up report.

### Results

**Client profiling/export:** fixed. `profile_dataset()` returns `columns` as a dictionary, and the portal now uses its keys to create the existing flat column-name rows. The regression test uploads CSV evidence, runs client profiling with export enabled, checks the three detected columns, verifies the generated URL starts with `/api/portal/download?name=`, confirms the same-organisation client receives an existing file, and confirms a different organisation receives **404**.

**Legacy chat authorization:** `/api/chat` remains process-wide and ADMIN-only in platform mode. The HTTP regression replaces the model turn with a test stub and checks the route independently by role: ADMIN receives **200** with the SSE path, AUDITOR receives **403**, and CLIENT receives **403**. No shared workspace/session access was opened to auditors or clients.

**Engagement assistant:** no new engagement-scoped endpoint was added. The current agent turn uses process-wide agent, registry/dataset caches and chat session state. Safely exposing it to auditors requires isolated per-user/per-engagement sessions and tool/evidence contexts, plus tests that prove global workspace files and shared state cannot be reached. That is a larger architectural change under the stated task rule, so it remains a recommended design item. The existing SSE contract was not changed.

**Defensive context validation:** `_stream_agent_turn` now rejects missing platform/user context deliberately before entering its work path. It re-reads the user from the platform database, checks active status and ADMIN role, and confirms the engagement exists and is accessible. ADMIN is required here because this legacy worker still uses process-wide files, tools, registry caches and session state. The HTTP route applies the same checks before launching the worker, so invalid context does not begin an SSE worker. A future isolated engagement assistant can safely add auditor access under its own scoped execution context.

No reconciliation calculations, database schema, frontend files, vendor directories, package dependencies or commit state were changed as part of this follow-up.

### Exact verification commands and results

Focused Stage 1 suite:

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result: **Ran 11 tests in 4.907s — OK.**

Full suite:

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 104 tests in 18.550s — OK (skipped=1).** The existing skipped test exercises the graceful no-Tesseract path; it is skipped because Tesseract is installed in this environment.

### Remaining limitation

Auditors still cannot use the process-wide `/api/chat`, by design. A new engagement-scoped assistant should be a separate implementation with membership checks on every turn, evidence-ID-only inputs, isolated user/engagement session and tool state, and the current SSE event contract. It should not be implemented by relaxing the legacy endpoint's role gate.

## Stage 1 Final Backend Completion — 1 December 2026

**Scope:** Implement the confirmed profiling export correction, keep the process-wide legacy chat ADMIN-only, add the guarded engagement-scoped assistant because the isolation boundaries could be enforced additively, and reject missing authenticated context before any legacy engagement worker starts. This section supersedes the earlier integration-defect section's statement that the scoped assistant was not implemented.

### Files changed for this completion

- `audit_agent/agent/engagement_assistant.py` — new local, engagement-isolated assistant service.
- `audit_agent/agent/loop.py` — optional agent step/tool event callback; existing callers retain the previous behavior when omitted.
- `audit_agent/web/platform_api.py` — safe profiling export summary formatting and org-scoped download URL regression path.
- `audit_agent/web/server.py` — scoped assistant HTTP/SSE routes and service initialization; legacy `/api/chat` continues to require ADMIN in platform mode.
- `tests/test_stage1_security.py` — role, scope, evidence, session, parser, and export/download regressions.
- `BACKEND_REPORTS.md` — current consolidated report and completion record.

The working tree already contained unrelated modifications before this completion. The list above is limited to files changed for this completion; no frontend, database schema, reconciliation calculation, dependency manifest, or vendor file was changed for it. No commit was made.

### Implementation and access controls

New routes:

- `POST /api/engagements/{engagement_id}/assistant/turn` — accepts a JSON body with `prompt`, optional `evidence_ids`, and optional `session_id`; returns the established SSE event stream (`status`, `tool_start`, `tool_result`, then `final` or `error`). The server authorizes the current user and validates the request/evidence before sending SSE headers or launching the model worker.
- `GET /api/engagements/{engagement_id}/assistant/sessions` — lists only the current user's sessions for an engagement.
- `GET /api/engagements/{engagement_id}/assistant/sessions/{session_id}` — retrieves only a session belonging to that same user and engagement.

ADMIN and an AUDITOR assigned to the engagement may use the scoped routes. CLIENT, unauthenticated, inactive, and unassigned AUDITOR requests are rejected. Engagement membership is checked on each turn and each session read. The tests also verify access is denied after membership revocation or engagement deletion. The legacy `/api/chat` stays ADMIN-only in platform mode; global datasets, workspace evidence, and shared sessions are not exposed to auditors or clients.

Evidence is attached by platform evidence ID, then re-read and checked for engagement ownership, active status, allowed extension, and resolved storage containment on each turn. The assistant stages copies into a per-turn temporary workspace and passes only those staged files to a fresh `AuditAgent`/tool registry. The tool allowlist includes document reading/classification, tabular/text parsing, cleaning/profiling, duplicate/anomaly analysis, reconciliation, and audit sampling. It excludes global collection, arbitrary Python execution, and report/export tools. Reconciliation is invoked with workbook export disabled in this chat flow. Per-user/per-engagement session files are isolated under the local output directory, written with restrictive local permissions, session IDs are random, and session ownership is checked on every access. Existing local Ollama configuration is reused; no remote model/API was introduced.

The legacy `_stream_agent_turn` now rejects a missing platform user before taking any worker action whenever an engagement ID is supplied. The profiling export failure was corrected by formatting `profile_dataset()`'s `columns` dictionary without list slicing. The regression confirms a valid `/api/portal/download` URL, same-organisation download success, and cross-organisation rejection.

### Verification

Commands run in the project directory:

```bash
python3 -m py_compile audit_agent/agent/engagement_assistant.py audit_agent/agent/loop.py audit_agent/web/server.py audit_agent/web/platform_api.py tests/test_stage1_security.py
python3 -m unittest tests.test_stage1_security -v
python3 -m unittest discover -s tests -v
```

Results:

- Python compilation: **passed**.
- Focused security/regression suite: **14 tests passed, 0 failures** (`tests.test_stage1_security`, 7.217s).
- Full suite: **107 tests, 0 failures, 1 skipped** (`unittest discover`, 20.910s).
- The single skip is the pre-existing test for the no-Tesseract fallback; Tesseract is installed in this environment.
- `git diff --check` found trailing whitespace in the pre-existing modified `FRONTEND_AUDIT_REPORT.md` only. That file was not edited as part of this completion, consistent with the no-frontend-change scope.

### Compatibility and remaining limits

- The assistant's transport and event names are compatible with the existing SSE style, but the frontend has no integration in this backend-only completion. The UI can call the scoped routes above and render the same event names; until then, the assistant is available through the HTTP API only.
- This remains a local evidence assistant, not a general-purpose unrestricted computer agent. It can only inspect platform evidence explicitly attached by ID and only through its allowlisted tools. The 20-file and 100 MB staged-evidence limits are intentional guardrails.
- The assistant does not produce a reconciliation workbook in chat because export/report tools are not exposed through this route. Existing platform reconciliation/export routes remain separately governed.
- Existing document-intelligence limits remain: XLSB uses the current value-reading adapter and is not formula-calculated; PPTX remains output-only; OCR/table extraction and unfamiliar layouts remain heuristic and require review. No new format support is claimed by this completion.
- Session persistence is isolated local JSON, not a database-backed conversation service. Concurrent turns within a session serialize; independent user/engagement sessions remain separate.

## Stage 1.2 — Deterministic Procedure Execution and Integration Defect Correction — 1 December 2026

**Scope:** Diagnose the two reported procedure-selector failures, add deterministic engagement-scoped execution using existing engines, verify current mutation and security routes over HTTP, and extend PDF/DOCX preview metadata. The browser procedure selector and frontend files were not changed. Backend work is complete; Antigravity must connect the selector to the route below before the browser flow is fixed end to end.

### Diagnosis and reproduction

I inspected the scoped assistant, agent loop, tool registry, analyzers, evidence services, platform routes, preview serialization, and the procedure selector in `audit_agent/web/static/index.html`.

The browser's non-reconciliation procedure selector currently sends a natural-language prompt to `/api/engagements/{id}/assistant/turn` and depends on Qwen to select and sequence tools. Its prompt names the original evidence filename, while the scoped assistant stages files under generated evidence-ID aliases. The deterministic registry's profiling and duplicate tools require an already-loaded `dataset_name`; they do not parse an evidence ID or original filename themselves. Thus a direct `profile_dataset` or `detect_duplicates` call on the original filename fails with “File must be inside the configured workspace or explicitly attached” (or, if addressed with a valid staged path but no preceding parse, “Dataset … not loaded”). The endpoint can still return HTTP 200 because that only confirms the SSE stream was opened.

There is also an SSE shape mismatch: `AuditAgent.run_turn()` emits tool results with `{ok, tool, data/error}`, but the selector reads `preview.data` and `preview.error`. A tool result may therefore be present in the stream but appear as no output in that selector.

Before implementing the route, I reproduced both paths using the actual HTTP/SSE handler, a real uploaded XLSX fixture, isolated temporary platform/evidence storage, and a deterministic Ollama response stub. In both scenarios `/api/engagements/{id}/assistant/turn` returned HTTP **200**, while the emitted tool result had `ok: false` and the original filename path error; the selector's `preview.data` lookup returned no result. This reproduces the execution-path defect without falsely representing a real model-generated success or depending on model nondeterminism.

### Implemented and verified

**New deterministic route:**

```http
POST /api/engagements/{engagement_id}/procedures/run
Authorization: Bearer <session-token>
Content-Type: application/json
```

Request example:

```json
{
  "procedure_id": "detect_duplicates",
  "evidence_ids": ["a1b2c3d4e5f6"],
  "parameters": {"key_fields": ["Reference", "Date", "Amount"]}
}
```

The only accepted top-level fields are `procedure_id`, `evidence_ids`, and `parameters`. Evidence is loaded only by platform evidence ID; all requested evidence must belong to the path engagement and pass current user authorization, retirement/processing checks, extension checks, and resolved engagement-storage containment. The runner does not accept paths, consult the process-wide registry, use global datasets, call Ollama, or invoke Python execution. Each run uses newly parsed evidence rows and the existing deterministic analyzer/parser functions. It emits an internal audit event containing the run ID, procedure/engine, status, evidence IDs, result hash, and review flag. It does not add a database table or persist the full result outside the HTTP response and existing audit-event metadata.

**Supported deterministic procedure IDs and parameter schemas:**

| Canonical ID | Selector/catalog alias | Required evidence | `parameters` | Output / review |
|---|---|---:|---|---|
| `profile_dataset` | `profile` | 1 tabular file | `{}` | Existing `profile_dataset` result; review required. Empty/unparseable tables fail. |
| `detect_duplicates` | `duplicates` | 1 tabular file | Optional `key_fields: string[]`; if omitted, the runner uses recognized reference, date, and amount fields. At least one valid key is required. | Existing duplicate groups/counts; candidate duplicates require review. Detail rows are bounded in the response. |
| `detect_anomalies` | `anomalies` | 1 tabular file | Optional `amount_field: string`, `date_field: string`; fields are validated and case/underscore normalized against parsed columns. | Existing anomaly result; no numeric amount values is a failure. Review required. |
| `audit_sample` | `sampling` | 1 tabular file | Optional `method: "random" | "monetary_unit"`, `sample_size: integer 1..500`, `amount_field: string` | Existing sampler with fixed seed `42` for reproducible results. Monetary-unit sampling requires a numeric amount column. Review required. |
| `document_extraction` | `pdf`, `read_pdf` | 1 document | `{}` | Extracted text, pages/tables where returned by the reader, audit fields, engine, OCR and confidence metadata; always review required. |
| Reconciliation | `reconciliation`, `multi_pass_reconcile` | 2 files | Not accepted by this route | Returns **409** with the existing `POST /api/reconciliation/run` route to preserve reconciliation validation, calculations, exception creation, and exports. |

The endpoint returns JSON, not SSE. Example success envelope:

```json
{
  "ok": true,
  "run": {
    "id": "<run-id>",
    "status": "COMPLETED",
    "procedure_id": "profile_dataset",
    "engine": "profile_dataset",
    "engagement_id": "<engagement-id>",
    "evidence": [{"id": "<evidence-id>", "filename": "ledger.xlsx", "format": ".xlsx", "sha256": "<hash>"}],
    "parameters": {},
    "result": {"row_count": 10, "column_count": 3, "columns": {}},
    "review_required": true,
    "created_at": "<UTC timestamp>",
    "export": {"available": false, "message": "This procedure returns structured JSON. Create and export a workpaper separately."},
    "result_hash": "<sha256>"
  }
}
```

**Error contract:** JSON `{ "error": "..." }`, with **400** for invalid procedure/parameters, **401** for missing or revoked authentication, **403** for role, membership, or engagement mismatch, **404** for unknown evidence/engagement, **409** when reconciliation is sent to this route, **415** for a format unsupported by that procedure, and **422** for invalid/failed evidence or engine errors. A failed engine result is never represented as `status: COMPLETED`.

**Permission matrix:**

| Caller | Result |
|---|---|
| ADMIN with a valid engagement | Allowed |
| AUDITOR assigned to the engagement | Allowed |
| AUDITOR not assigned to the engagement | 403 |
| CLIENT | 403 |
| No session / logged-out token | 401 |
| Evidence from another engagement | 403 |

The legacy global `/api/chat` authorization remains ADMIN-only. Existing engagement assistant session separation and revocation checks remain in place.

**Verified format/result matrix:**

| Procedure/input | Verification |
|---|---|
| Profiling CSV | Genuine CSV uploaded and executed through actual HTTP route; structured row/column result returned. |
| Duplicate detection XLSX | Genuine openpyxl `.xlsx` uploaded and executed; duplicate group and row counts verified. |
| Anomaly review and sampling CSV | Actual HTTP routes invoked the existing engines; amount parsing and sample count checked. |
| Legacy `.xls` | A genuine BIFF `.xls` fixture was created from XLSX with installed LibreOffice in a temporary directory, uploaded, then profiled successfully through the route. It was not produced by renaming another format. |
| Text-native PDF | Genuine one-page PDF fixture uploaded, previewed, and extracted through the route. |
| Scanned PDF/OCR | Genuine image-backed PDF fixture uploaded; Poppler/Tesseract extracted content and returned `ocr_used: true` and `review_required: true`. |
| XLSB | The existing `.xlsb` parser adapter and dependency are present, and the new route delegates to that parser. No genuine XLSB fixture or local writer exists in this environment, so end-to-end XLSB procedure execution is **not independently verified**. No renamed fixture was used. |
| DOCX preview/extraction | Genuine DOCX ZIP/XML fixture previewed and extracted through the route. |
| PPTX input | Unsupported; the existing PPTX capability is output-only. |

Other tabular formats accepted by the existing parser (TSV, JSON, JSONL) are routed through that parser by the new procedure runner but were not separately exercised by the Stage 1.2 HTTP fixtures. No broader semantic extraction capability is claimed.

### Document preview contract

`GET /api/evidence/{evidence_id}/preview` keeps its existing fields (`id`, `filename`, `type`, `columns`, `sample_rows`, `row_count`, and legacy `text`) and additively returns for PDF/DOCX:

```json
{
  "type": "pdf",
  "text": "<legacy text preview>",
  "full_text": "<bounded extracted text>",
  "pages": [{"page": 1, "text": "...", "tables": [], "ocr": true, "confidence": 0.91}],
  "page_confidences": [{"page": 1, "score": 0.91, "method": "tesseract_word_confidence"}],
  "ocr_used": true,
  "ocr_attempted": true,
  "extraction_confidence": {"score": 0.91},
  "document_type": "invoice",
  "document_type_confidence": 0.85,
  "overall_confidence": 0.88,
  "extracted_fields": {"invoice_or_ref_numbers": ["456"], "dates": [], "monetary_amounts": [], "emails": []},
  "review_required": true,
  "review_status": "REVIEW_REQUIRED",
  "processing_status": "PARSED"
}
```

Native-text pages have a `page_confidences` entry with `score: null` and `method: "unavailable"`; DOCX has no pagination from the existing extractor, so it returns `pages: []` and `page_confidences: []`. DOCX confidence is the existing document-classifier score, not a calibrated extraction/OCR score. Every extracted document is marked for review; `review_status` differentiates OCR/low-confidence extraction from text that still requires auditor confirmation.

### Client and workpaper integration verification

New actual-HTTP tests cover client upload and rejected extensions, an invalid XLSX stored with `processing_status: FAILED`, a client document request moving to `SUBMITTED`, manual reconciliation matching, client denial of manual matching, workpaper creation/submission, blocked approval while exceptions remain open, approval after the open exceptions are resolved, same-organisation download success, and cross-organisation download rejection. State-changing checks use each test's temporary database and output/storage directories. Existing demo engagements, user evidence, reports, and generated files were not modified or deleted by the tests.

### Files changed for Stage 1.2

- `audit_agent/platform/procedures.py` — new strict allowlisted deterministic runner.
- `audit_agent/web/platform_api.py` — route registration, authorization, structured error forwarding, and expanded preview response serialization.
- `audit_agent/platform/services.py` — additive PDF/DOCX preview extraction metadata.
- `tests/test_stage1_2_procedures.py` — six actual-HTTP integration tests using isolated data and genuine CSV/XLSX/XLS/PDF/OCR/DOCX fixtures.
- `BACKEND_REPORTS.md` — this Stage 1.2 record and current status.

No frontend HTML/CSS/JavaScript, vendor files, reconciliation calculations, database schema, dependencies, seed records, or existing audit output files were changed for Stage 1.2. No commit, push, reset, clean, or branch switch was performed. The working tree contained unrelated existing changes before this task; those were preserved.

### Verification commands and exact results

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result: **Ran 14 tests in 7.820s — OK.** This includes legacy `/api/chat` ADMIN-only behavior, scoped assistant role/session/evidence isolation, logout, and the profiling export regression.

```bash
python3 -m unittest tests.test_stage1_2_procedures -v
```

Result: **Ran 6 tests in 9.389s — OK.** The suite exercises the new route and existing mutation/download/preview routes over HTTP.

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 113 tests in 29.943s — OK (skipped=1).** The skipped test is the existing graceful no-Tesseract test; Tesseract is installed here.

```bash
python3 -m py_compile audit_agent/platform/procedures.py audit_agent/platform/services.py audit_agent/web/platform_api.py tests/test_stage1_2_procedures.py
```

Result: **passed**.

```bash
git diff --check
```

Result: reports one trailing-space line at `FRONTEND_AUDIT_REPORT.md:117`, which was already modified before this Stage 1.2 task and was not changed here. A targeted diff check of the Stage 1.2 tracked Python/report files passed. The new Python files also compile successfully.

### Implemented but not independently verified

- Genuine XLSB execution remains unverified due to the lack of a genuine XLSB fixture or local writer; this is not represented as proven support by the Stage 1.2 integration results.
- TSV, JSON, and JSONL use the existing parser dispatch in the runner but were not each given a separate HTTP fixture in this pass.
- The text-native PDF page-level confidence score is unavailable from existing extraction engines and is returned as null; OCR word confidence is available per page.

### Unsupported, failed, and remaining limitations

- PPTX input is unsupported; PPTX output generation remains unchanged.
- `multi_pass_reconcile` is intentionally not duplicated in the general procedure route. It remains available through the established `/api/reconciliation/run` workflow, which was exercised for matching and workpaper gating.
- At the time of the Stage 1.2 backend implementation, the old procedure selector still used the assistant SSE endpoint. Antigravity later connected the selector to `/api/engagements/{id}/procedures/run`; see the frontend integration report and the final corrective-pass note below. The SSE status alone is not a deterministic procedure result.
- General procedure results are returned in the HTTP response and hashed in the audit log, but are not persisted as a new result table. The route does not automatically generate an XLSX/PDF/PPTX; workpaper creation/export remain separate operations.
- OCR and extracted fields are heuristic and always require human review; model confidence is not used to mark financial work as approved.

## Final Stage 1 Independent Integration Audit — 1 December 2026

This review inspected the current working-tree backend and `audit_agent/web/static/index.html`, compared them with `FRONTEND_AUDIT_REPORT.md`, and reran the requested tests and syntax checks. No application source files were changed during this audit. The working tree contained unrelated modifications, deleted report files, backups, and generated outputs; they were left untouched.

### API contract and access-control findings

| Flow | Current contract and verification |
|---|---|
| Deterministic procedures | The UI sends `procedure_id`, `evidence_ids`, and `parameters` to `POST /api/engagements/{id}/procedures/run`. It checks `ok`, a `run` object, `run.status === "COMPLETED"`, and a nonempty result before rendering success. The backend restricts this to ADMIN/AUDITOR, checks engagement membership, and validates evidence ownership and storage scope. |
| Reconciliation | The UI sends `engagement_id`, left/right evidence IDs, mapping/rules, and optional vendor-master/purchase-register evidence IDs to `POST /api/reconciliation/run`. The backend checks every evidence item against the selected engagement and returns the engine run and export metadata. The UI requires a result, but does not also require a completed run status and run ID before showing completion. |
| Assistant and sessions | The UI uses the engagement-scoped session list, session fetch, and SSE turn routes with `session_id` and `evidence_ids`. The service rechecks active-user status, role, engagement membership, evidence ownership, and user/engagement session isolation. `/api/chat` and global workspace fallbacks remain ADMIN-only in platform mode. |
| Evidence preview | `GET /api/evidence/{id}/preview` uses the authenticated API wrapper. Backend evidence access and engagement membership are checked before preview data is returned. |
| Client portal | Upload uses `/api/portal/upload`; profiling and other self-service work use `/api/portal/run` with `capability`, `evidence_ids`, and optional `export`. Profiling exports return `/api/portal/download?name=...`. Backend download paths are organisation-scoped and traversal-checked. Focused tests verify same-organisation success and cross-organisation rejection. |
| Workpapers | Create, update/transition, and export paths use the corresponding `/api/workpapers` routes. Backend checks role, engagement membership, evidence scope, release status for clients, and export format. Browser report evidence records client and auditor exports. A procedure-result handoff defect is detailed below. |
| Admin logs | The UI calls `/api/admin/logs`; the route is ADMIN-protected. The UI sends `level=ERROR` for the error view, but the backend does not filter on that query parameter. The frontend then applies a heuristic filter that can include deletion events in “Errors & failures.” |

The API wrapper sends bearer and `X-Genesis-Token` headers for fetch requests. Native download links rely on the same-origin HttpOnly session cookie set during login; the backend explicitly supports this, so download anchors do not need an auth token in the URL.

### Integration defects that block commit readiness

1. **Deterministic result to workpaper handoff is incomplete.** `renderProcedureResult()` calls `openWorkpaperForm()` with the result object but does not supply its `fromRun` argument. The form submits `run_id: fromRun || null` and does not submit the procedure result’s `evidence_ids`. The backend workpaper create handler only hydrates stored results from a reconciliation run. Consequently, creating a workpaper from a deterministic procedure result can create a draft without the evidence and result linkage implied by the UI. General procedure results are only returned in the HTTP response and logged by hash; they are not persisted as a reusable run record. This flow needs a deliberately supported, validated handoff before it can be considered complete.

2. **Client capability UI can mark an incomplete 200 response as completed.** `runCapability()` checks only `res.ok`, then defaults a missing `res.data.run` to `{}`, marks the card done, and removes the Run button. A malformed or incomplete successful HTTP response can therefore appear successful without a usable engine result. Require the expected run payload and usable result before setting the completed state.

3. **Reconciliation UI success validation is weaker than the deterministic procedure UI.** It requires a truthy result but does not verify run status or ID. The current backend returns a completed engine run, and tests pass, but the UI should validate the run envelope before displaying success.

These are integration findings, not a reason to alter authentication or financial calculations. They were reported without editing frontend or backend code in this audit.

### Procedure results and browser evidence

- The current deterministic procedure screen maps profiling, duplicates, anomalies, sampling, and document extraction to the deterministic procedure endpoint. Source checks show it only renders success after a completed status and result. Dedicated reconciliation remains on `/api/reconciliation/run`.
- The backend test suite covers valid and invalid anomaly inputs, sampling, profiling, duplicate detection, CSV/XLSX/XLS, native/scanned PDF, and DOCX extraction. The frontend report records successful ADMIN/AUDITOR procedure and reconciliation workflows, CLIENT denial of team procedures, previews, role switching, and zero browser console errors.
- I reviewed the reported Chrome/CDP workflow results and confirmed several referenced screenshot files exist, including the auditor reconciliation, anomaly, PDF OCR, and client portal screenshots. I did not rerun an interactive browser workflow during this independent audit; the browser results remain report-provided evidence rather than a fresh reproduction here.
- Genuine XLSB execution remains unverified. PPTX input remains unsupported (PPTX is output-only).

### Verification performed in this audit

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 113 tests in 31.551s — OK (skipped=1).**

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result: **Ran 14 tests in 7.353s — OK.**

```bash
python3 -m unittest tests.test_stage1_2_procedures -v
```

Result: **Ran 6 tests in 9.318s — OK.**

```bash
python3 -m py_compile audit_agent/agent/loop.py audit_agent/agent/engagement_assistant.py audit_agent/platform/services.py audit_agent/platform/procedures.py audit_agent/tools/parser.py audit_agent/tools/registry.py audit_agent/web/platform_api.py audit_agent/web/server.py tests/test_audit_agent.py tests/test_platform_api.py tests/test_platform_phase3.py tests/test_stage1_security.py tests/test_stage1_2_procedures.py
```

Result: **passed**.

The frontend contains two inline script blocks. Both passed `node --check` using Node **v22.23.5**.

```bash
git diff --check
```

Result: **failed** on trailing whitespace at `FRONTEND_AUDIT_REPORT.md:117` (`**Branch:** `stage1-critical-fixes`  `). This report formatting issue was not changed in the audit.

The test suite generated additional workbook/report files under `audit_output/`; they were retained. No files were staged or committed.

### Final Stage 1 verdict

Backend role checks, engagement/evidence isolation, scoped assistant sessions, and API test coverage are in good shape based on source inspection and the passing tests. Browser evidence is substantial but was not freshly reproduced here. Stage 1 is **not ready for a reviewed commit** until the deterministic-result-to-workpaper handoff and client capability false-success state are corrected and verified. Reconciliation should also validate its run envelope before showing completion. No database/schema or financial-logic changes are recommended by this audit.

## Phase 1 Final Backend Corrective Pass — 1 December 2026

This section supersedes the earlier pending-closeout verdict above. Scope was limited to secure procedure-result workpaper creation and document extraction failure reporting. No frontend, financial calculations, schemas, user evidence, backups, or existing audit outputs were changed by the implementation.

### Files changed in this corrective pass

- `audit_agent/web/platform_api.py`
- `tests/test_stage1_2_procedures.py`
- `BACKEND_REPORTS.md`

### Fixes implemented

**Secure procedure-result-to-workpaper handoff:** `POST /api/workpapers` now accepts `run_id`, `procedure_id`, `engagement_id`, `evidence_ids`, `result`, and `result_hash` for deterministic procedure runs. It verifies the run against the existing `procedure_run_completed` audit event: event target/run ID, engagement, completed action/status, audit-team role, procedure ID, recorded evidence IDs, and recorded result hash. The runner and verifier share a sorted-key canonical JSON hash with recursive finite-number normalization, then constant-time compare both the submitted hash and recomputed hash with the server-recorded hash. It verifies current user access to the engagement and every evidence record, and rejects missing, failed, unknown, cross-engagement, mismatched, or tampered handoffs. The workpaper stores the verified run metadata, result, hash, and evidence IDs through the existing `WorkpaperService`; new records remain `DRAFT`. Existing submission, exception, and approval rules remain in force. The audit event already held sufficient authoritative metadata and result hash, so no schema migration or new persistence table was needed.

**Document extraction failure:** the client document-extraction capability now returns HTTP 422 with a sanitized, useful engine error when `read_pdf` reports failure, and rejects invalid engine response types. It no longer returns a successful capability result for an extraction error. The engagement-scoped deterministic document route already converted `read_document` errors or empty text into HTTP 422; the new client-path regression test covers the previously unchecked route.

### Focused handoff and extraction coverage

Added HTTP regression tests for successful linked draft creation; modified result; modified hash; unknown run; failed run; mismatched evidence/procedure; cross-engagement run/evidence; unauthorized user; and client document-extraction engine failure. Existing workpaper lifecycle tests continue to verify blocked approval with open exceptions and approval after resolution.

At the time of this corrective pass, the frontend file was not changed and still needed to submit the required run/evidence/result fields. The later frontend alignment is recorded in `FRONTEND_AUDIT_REPORT.md`; the final numeric-normalization repair below covers its JSON round trip.

### Validation commands and actual results

```bash
python3 -m unittest tests.test_stage1_2_procedures -v
```

Result: **Ran 15 tests in 16.939s — OK.** Includes the new handoff cases and document-extraction failure regression.

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result: **Ran 14 tests in 7.212s — OK.**

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 122 tests in 37.578s — OK (skipped=1).** The existing Tesseract-absence graceful-path test is skipped because Tesseract is installed.

```bash
python3 -m py_compile audit_agent/web/platform_api.py tests/test_stage1_2_procedures.py
```

Result: **passed**.

```bash
git diff --check
```

Result: **passed** with no whitespace errors.

The focused and full suites created generated workbook/report outputs under `audit_output/`; those files were preserved. No files were staged or committed.

### Remaining limitations

- The frontend now submits all six handoff fields; the later browser report identified a whole-number float serialization mismatch, addressed in the final numeric-normalization repair below.
- Genuine XLSB end-to-end execution remains unverified. PPTX input remains unsupported; PPTX is output-only.

## Final Procedure Hash Normalization Repair — 1 December 2026

### Changes

- `audit_agent/platform/procedures.py` now provides shared `canonical_result_json()` and `canonical_result_hash()` helpers used when recording a successful deterministic procedure run.
- The canonicalizer recursively processes dictionaries and arrays, converts finite whole-number floats to integers (`410.0` and `410` therefore hash identically), retains fractional floats without rounding, and rejects NaN and infinities.
- `audit_agent/web/platform_api.py` uses that same helper to recompute the submitted result hash in `_verified_procedure_handoff()`. It still compares the recomputed and submitted hashes against the server-recorded hash and preserves the run, procedure, engagement, evidence, membership, and authorization checks.
- `tests/test_stage1_2_procedures.py` covers nested browser-style number round trips, fractional distinction, non-finite rejection, a browser-rounded genuine run producing a linked `DRAFT` workpaper, tampered result/hash rejection, and a document extraction engine error after accepted evidence reaches the deterministic procedure route. The extraction regression asserts HTTP 422, no completed run in the response, and a `procedure_run_failed` audit event.

### API contract

`POST /api/workpapers` procedure handoff continues to accept `run_id`, `procedure_id`, `engagement_id`, `evidence_ids`, `result`, and `result_hash`. The result must canonicalize to the same SHA-256 hash stored for the genuine successful run. Invalid or non-finite result data is rejected; successful linkage creates a draft and does not approve or sign it. `POST /api/engagements/{engagement_id}/procedures/run` returns a failed extraction as HTTP 422 and records a failed procedure event when its underlying document reader reports an error.

### Validation

```bash
python3 -m unittest tests.test_stage1_2_procedures tests.test_stage1_security -v
```

Result: **Ran 33 tests — OK.** This includes the existing role, evidence-scope, tampering, and approval-control coverage plus the added canonicalization and post-start extraction-failure regressions.

```bash
python3 -m py_compile audit_agent/platform/procedures.py audit_agent/web/platform_api.py tests/test_stage1_2_procedures.py
git diff --check
```

Both checks passed. The full suite was not rerun per the task instructions; its latest reported result remains 122 tests with one skip.

## Phase 2.1.2 — Engagement-Scoped Session Lifecycle

### Root cause and scope

The engagement assistant already stored sessions under a per-user, per-engagement directory and exposed scoped create/list/read behavior. It did not expose delete, rename, archive, or restore operations, and the existing list omitted titles/archive state. The platform Admin chat UI was still directed to the legacy ChatSessionStore, whose files are process-wide and are not engagement-scoped.

### Files changed for this phase

- audit_agent/agent/engagement_assistant.py
- audit_agent/web/server.py
- tests/test_stage1_security.py
- BACKEND_REPORTS.md

No frontend file, schema, dependency, vendor file, evidence, or generated audit output was changed.

### Endpoint contracts

- GET /api/engagements/{engagement_id}/assistant/sessions?archived=0|1|all&q=... returns { "sessions": [...] }. The default is active sessions only; archived=1 returns archived only, and archived=all returns both. Search is case-insensitive over titles.
- GET /api/engagements/{engagement_id}/assistant/sessions/{session_id} returns the selected session metadata and event history.
- PATCH /api/engagements/{engagement_id}/assistant/sessions/{session_id} accepts {"title"?: string, "archived"?: boolean} and returns { "ok": true, "session": ... }. Titles are trimmed, control characters are replaced with spaces, and empty or over-120-character titles are rejected. Omitted fields remain unchanged.
- DELETE /api/engagements/{engagement_id}/assistant/sessions/{session_id} removes only that scoped JSON file and returns { "ok": true, "session_id": ... }.
- Missing/invalid fields and IDs return 400; unauthenticated or inactive users receive 401; forbidden roles or scope receive 403; missing engagements/sessions receive 404. Continuing an archived session returns 409 until it is restored.

### Permission and ownership model

- ADMIN: may use scoped lifecycle operations in engagements allowed by the current admin policy. An organisation-bound Admin is restricted to that organisation; the system Admin with no org_id retains system-wide engagement access. Each Admin still sees only their own session files.
- AUDITOR: must be the engagement creator or an assigned member and can access only their own sessions.
- CLIENT: denied all audit-team assistant session operations.
- Session paths derive from the authenticated user ID and engagement ID, and loaded JSON is checked against both fields and its stored session ID. Guessing or substituting another engagement's ID does not grant access.

### Persistence and isolation

Session JSON remains in the existing output_dir/engagement_assistant/<user-engagement-scope>/<session_id>.json format. Writes use a same-directory temporary file plus atomic os.replace; lifecycle operations and assistant turns share per-user/per-engagement/per-session locks. Delete unlinks only the selected session; archive retains messages and metadata. Existing files without Phase 2 metadata remain readable: title is inferred from the first user prompt where available, archive defaults to false, and missing timestamps fall back to legacy timestamps or file modification time.

In platform mode, the legacy process-wide /api/chat and /api/sessions* routes now return 403, including for Admin, to prevent cross-engagement conversation history from being exposed. Standalone local mode continues to use its existing legacy session store. **Frontend integration remains required for platform Admin:** the current UI was still routing Admin through the legacy endpoints at the time of this backend-only task, so its Admin chat/session controls must be switched to the scoped endpoints before those controls work in platform mode. No frontend changes were made here.

### Security and lifecycle tests

The HTTP regression in tests/test_stage1_security.py now covers Admin and assigned Auditor session creation/listing, delete, rename, archive/restore, client and unauthenticated denials, inactive-user denial, organisation-bound Admin denial across organisations, unassigned Auditor denial, cross-engagement and cross-user isolation, deleted-session 404, archived active-list exclusion, invalid IDs/titles, legacy-session metadata defaults, and concurrent same-ID sessions for two users without content overwrite. It also verifies that platform legacy global chat/session routes are blocked and that engagement membership revocation takes effect.

### Validation results

```bash
python3 -m unittest tests.test_stage1_security.Stage1HttpFallbackTests.test_legacy_global_routes_require_admin_session tests.test_stage1_security.Stage1HttpFallbackTests.test_engagement_assistant_auth_evidence_and_session_isolation -v
```

Result: **Ran 2 tests — OK.**

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 126 tests — OK (skipped=1).** The existing Tesseract-missing graceful-path test is skipped because Tesseract is installed.

Python compilation checks and git diff --check passed. No Git changes were staged or committed.

## Phase 2.2 — Chat-to-Evidence Integration (Backend)

### Root cause and implementation

The engagement-scoped assistant already accepted `evidence_ids`, checked each record through the authenticated EvidenceService, copied files into a per-turn engagement sandbox and exposed allowlisted tools. The missing link was evidence-grounded context and a stable source/status payload: the model mainly received filenames and upload status, and the final SSE event did not carry evidence references.

The scoped turn now uses the existing `EvidenceService.preview_evidence()` and local document readers to produce bounded excerpts. It ranks text chunks against the prompt, retains PDF page or spreadsheet sheet locations where the extraction service provides them, and includes evidence ID, filename, document type, upload status, extraction status and available source locations in the existing `clarity` and `final` SSE events. Grounding instructions require the model to distinguish directly supported facts, inferences and unavailable information, and forbid unsupported page/sheet citations or invented document facts. Selected evidence IDs and reference metadata remain in the user-and-engagement-isolated session; raw extracted context is bounded and passed as part of the assistant message.

Limits are 20 evidence files and 100 MB staged per turn/session, 6,000 characters of context per evidence item and 24,000 characters across a turn. The assistant tools remain available for deeper inspection of the staged original. Failed or unsupported extraction is reported as a status with no excerpt. A missing explicitly selected record returns 404; inaccessible or cross-engagement evidence returns 403; retired evidence returns 400. Previously attached evidence that has since been deleted or retired is represented in the next turn as `DELETED` or `RETIRED` with `NOT_AVAILABLE`, and is not staged. Empty evidence selection and existing no-evidence chat remain supported.

### Files changed

- `audit_agent/agent/engagement_assistant.py`
- `tests/test_stage1_security.py`
- `BACKEND_REPORTS.md`

No frontend, database schema, dependency, evidence file, audit output or backup was changed by the implementation. No Git changes were staged or committed.

### API contract for Antigravity

No new endpoint was added. Continue using:

`POST /api/engagements/{engagement_id}/assistant/turn`

Request JSON:

```json
{
  "prompt": "Review these selected files and identify the supported dates and amounts",
  "evidence_ids": ["evidence-id-1", "evidence-id-2"],
  "session_id": "optional-existing-session-id"
}
```

`evidence_ids` is an optional list of evidence ID strings; omit it or send `[]` for a turn without newly selected files. A continuing session also revalidates its previously attached evidence. The response remains `text/event-stream` with the existing SSE event names. The `clarity` event now additively includes:

```json
{
  "session_id": "...",
  "evidence_references": [
    {
      "evidence_id": "...",
      "filename": "statement.pdf",
      "document_type": "bank_statement",
      "processing_status": "PARSED",
      "extraction_status": "AVAILABLE",
      "source_locations": [{"page": 2}],
      "context_truncated": false
    }
  ],
  "evidence_statuses": "same reference objects",
  "context_truncated": false
}
```

The terminal `final` event adds `evidence_references` and `context_truncated` to the existing `content` and `session_id` fields. Extraction statuses include `AVAILABLE`, `PARTIAL`, `FAILED`, `UNSUPPORTED`, and `NOT_AVAILABLE`. A tabular sample is marked `PARTIAL` because it is only a bounded preview; the staged-file tools are available for additional analysis. Page or sheet locations are included only when the existing parser returns them; the API makes no cell-level citation claim. Before SSE starts, request errors use JSON with `{ "error": "..." }`: 400 for malformed, retired or invalid requests, 401 for inactive/unauthenticated users, 403 for inaccessible or cross-engagement evidence, 404 for explicitly selected missing evidence, and 413 when the staging limit is exceeded. Extraction failures after accepted evidence are communicated as evidence status in the SSE stream rather than falsely reported as extracted context.

### Tests and actual results

New `unittest` coverage verifies one and multiple selected evidence items, extracted content included in the model request, evidence references and statuses in SSE, cross-engagement and permission failures, explicitly missing and previously attached deleted evidence, failed and unsupported extraction, empty selection, no-evidence session behavior, and per-item/per-turn context limits. Existing HTTP tests continue to cover session and engagement isolation; the evidence remains constrained by `EvidenceService.get_evidence()` and engagement membership before staging.

```bash
python3 -m unittest tests.test_stage1_security -v
```

Result after the final fixture correction: **20 tests — OK** (the module was also included in the full-suite run below).

```bash
python3 -m unittest discover -s tests -v
```

Result: **Ran 132 tests in 53.870s — OK (skipped=1).** The existing Tesseract-missing graceful-path test is skipped because Tesseract is installed.

### Limitations

Full extracted text is not persisted at upload time in the current schema. This implementation reuses the existing preview/readers to obtain bounded turn context; for some formats that means parsing the selected evidence again. The model receives only bounded excerpts and must use the staged-file tools for deeper or complete analysis. OCR quality remains dependent on the existing local OCR setup. The frontend must consume the additive `evidence_references` and status fields; no frontend file was changed in this backend task.

## Phase 2.3 — Engagement-Scoped Reconciliation Chat Turn

### Root cause

The reproduced engagement assistant session contained both selected evidence IDs and successfully extracted spreadsheet context: the bank book was parsed from `Sheet1`, and the bank statement from `estatement`. Its event sequence ended with `user`, `clarity`, then `error`; there was no `tool_start`, so the deterministic reconciliation procedure had not begun. The failed turn lasted about 46 seconds, while the Ollama client used a 45-second request timeout. This is consistent with a timeout during model planning before tool selection. The original provider exception was not persisted, so the exact raw exception from that historical turn cannot be recovered. The service then converted Ollama errors into a generic “local model unavailable” message, obscuring the category.

### Changes

For an explicit bank/book reconciliation request, the engagement-scoped assistant now validates the selected evidence, stages the two files in its isolated per-turn workspace, parses them through the existing tabular parser, assigns server-generated dataset names, infers bank versus book from filename and column signals, and invokes the existing `multi_pass_reconcile` engine. It does not rely on model-generated paths, dataset names, or tool choice. If there are not exactly two usable sources, source roles are ambiguous, or required date/amount mappings cannot be identified, it asks for clarification or returns a typed failure instead of claiming completion. Reconciliation calculations are unchanged. Potential matches that need human confirmation remain review items.

The stream emits `tool_start` and `tool_result` events for parsing and reconciliation, then a `final` event with `status`, an execution identifier, engine name, summary and structured result. Matched, unmatched, review-required and control-total information is returned. Detailed match and review lists are capped at 100 records and indicate when truncated; this bounds the streamed response while retaining aggregate totals.

Ollama failures now retain a specific category (unavailable, timeout, model unavailable, invalid response, tool-selection failure, or request failure) and produce useful sanitized SSE error messages. The existing Attach Files fast-fallback route remains intact. No frontend or reconciliation calculation changes were made.

### Files changed for this workflow

- `audit_agent/agent/engagement_assistant.py`
- `audit_agent/agent/ollama_client.py`
- `tests/test_stage1_security.py`
- `BACKEND_REPORTS.md`

### Exact-file acceptance run

The two exact user workbooks already stored as engagement evidence were copied by the test harness into a temporary database and evidence root. The acceptance run did not alter the stored evidence, project database, generated audit outputs, workpapers or user files. Both workbooks loaded successfully: 4,364 bank-book rows from `Sheet1` and 4,733 bank-statement rows from `estatement`. The deterministic route emitted parse events for both and then invoked `multi_pass_reconcile`; a mocked Ollama timeout was never called.

The final event reported `COMPLETED`, engine `multi_pass_reconcile`, 1,959 confirmed matches, 2,385 review candidates, zero unmatched book rows, zero unmatched bank rows, and 9 grouped-allocation review items. Control totals were available: book and bank net movement [amount withheld] each (variance 0.00), opening balances [amount withheld] each (variance 0.00), and closing balances [amount withheld] each (variance 0.00); bank-balance control failures were zero. The engine's own date-and-amount candidate count includes pairs still requiring confirmation; the response separately reports confirmed matches and review candidates. The matched and review detail arrays were capped at 100 entries and marked truncated. These acceptance figures validate integration behavior and do not convert review candidates into approved matches.

The local Attach Files fallback was separately exercised with isolated synthetic workbooks to ensure it still dispatches reconciliation. The exact two user workbooks were tested through the engagement Select Evidence path, matching the reported reproduction.

### Tests and verification

Focused commands:

```bash
python3 -m unittest tests.test_stage1_security.Stage1ServiceTests.test_explicit_bank_reconciliation_runs_deterministically_without_ollama tests.test_stage1_security.Stage1ServiceTests.test_explicit_reconciliation_asks_for_files_without_false_completion tests.test_stage1_security.Stage1ServiceTests.test_local_attach_fast_fallback_still_reconciles_in_isolated_workspace tests.test_stage1_security.Stage1ServiceTests.test_scoped_assistant_preserves_specific_ollama_failure_category tests.test_stage1_security.Stage1ServiceTests.test_ollama_client_classifies_unavailable_timeout_and_invalid_response -v
python3 -m unittest tests.test_stage1_security.Stage1ServiceTests.test_scoped_reconciliation_result_is_streamed_over_chat_endpoint -v
```

Results: **5 tests passed**, then **1 test passed**. After the generic-error compatibility check was corrected, the focused error-category/session-isolation pair also passed: **2 tests passed**.

Full suite:

```bash
python3 -m unittest discover -s tests -v
```

Result on the final implementation: **138 tests in 49.949s — OK (skipped=1)**.

Compilation and whitespace validation:

```bash
python3 -m py_compile audit_agent/agent/engagement_assistant.py audit_agent/agent/ollama_client.py
git diff --check
```

Both passed. No frontend test or browser automation was run; the verification exercised the backend SSE route through its HTTP integration test. No changes were staged or committed.

### Limitations

The deterministic route is intentionally limited to clear requests with exactly two selected bank/book datasets. Ambiguous roles or mappings require user clarification. The original historical Ollama exception was not recorded, so timeout is strongly indicated by event timing and configured timeout, rather than proven from a preserved raw exception. The response truncates per-item detail lists at 100 entries; the reconciliation engine's calculations and aggregates remain intact.

## Phase 2.3 — Universal Document Intelligence (Backend)

### Contract and integration

Added `audit_agent.tools.document_intelligence` as a typed extraction layer alongside the existing parser outputs. Its versioned JSON-safe contract includes `DocumentReadResult`, `DocumentMetadata`, `DocumentSection`, `ExtractedTable`, `ExtractedRow`, `ExtractedCell`, `FieldCandidate`, `SourceLocation`, `ExtractionWarning`, and `ValidationResult`. Metadata retains evidence ID, source filename, hash and version when available, document identity/confidence, purpose, task relevance, parser/method/version, and separate processing/extraction statuses. Each normalized candidate keeps its raw value, transformation, confidence, review flag/reason, and source location.

`EvidenceService.read_document_intelligence(evidence_id, user)` enforces the existing engagement authorization before returning the structured result. It does not persist a duplicate extraction cache or alter the database schema. The engagement-scoped assistant reads the validated, staged evidence through this contract, adds concise table/field/warning summaries to its bounded context, and exposes document purpose, relevance, candidate fields, and missing information in its existing evidence references. Its system context labels document contents as untrusted data and distinguishes source values, normalized candidates, interpretation, and unknown information. Explicit reconciliation turns defer to the existing reconciliation parser so that a workbook is not parsed once for chat context and again for the deterministic procedure. Financial calculations and procedure execution remain unchanged.

The pipeline caps a source file at 100 MB, archive expansion at 250 MB, inspection at 100 worksheets, 300 columns per sheet, 5,000 rows per table, 100,000 cells per document, and 100 pages for PDF readers that support page selection. Assistant context remains capped at 6,000 characters per evidence item and 24,000 characters per turn. CSV/JSON inputs are subject to the source-size and row limits. Large files produce explicit truncation warnings and `PARTIAL` status.

### Extraction and traceability

- XLSX/XLSM uses the existing openpyxl library and inspects usable worksheets rather than selecting only one. It detects candidate header rows, combines common two-row headers, flags duplicate/missing headers and repeated header rows, and records sheet, row, column, and A1 cell references. Formula text, cached values, cache availability, and number formats are retained where openpyxl exposes them. A missing cached result is reported; GenesisAI does not calculate workbook formulas.
- XLSB and legacy XLS reuse the existing pyxlsb/xlrd paths where installed. The XLSB adapter is streamed with row/cell limits. These readers currently expose values only; formula text, cache availability and number formats are explicitly marked unavailable.
- CSV/TSV use dialect detection with a review warning for ambiguous delimiters, retain original headers and values, flag row-width errors, and detect repeated headers. JSON/JSONL retain record keys and raw values; malformed input fails explicitly.
- DOCX uses the standard-library OOXML reader to preserve paragraph/heading order and tables, including table/row/column locations and heading context. It does not rely on an unlisted python-docx dependency.
- PDF pages and text are retained with page numbers. PDF table bounding boxes and table locations are included when the underlying reader supplies them. OCR lines retain available coordinates and word confidence. OCR, low confidence, missing OCR, uncertain table alignment, and text-only extraction are surfaced as warnings. Images reuse the existing local Tesseract reader and are not represented as reliable tables when only OCR text exists.
- PPTX input returns `UNSUPPORTED`; the existing PPTX reporter is output-only.

The runtime used for this verification has openpyxl, pyxlsb and xlrd installed; pdftotext, Tesseract and Poppler are available. pdfplumber, pypdf and python-docx are not installed. No package was installed. Consequently, text PDF extraction and local OCR were exercised, but native PDF table bounding-box extraction is only covered by adapter tests for readers that provide tables; it is not an available runtime path here.

### Financial candidates, identity and validation

Candidate mappings include transaction/posting/document/due dates, party, account/reference and invoice numbers, description/narration, debit, credit, amount, running/opening/closing balance, currency, tax/GST, and period phrases where source labels exist. Table fields and labeled prose amounts/identifiers remain candidates, not verified facts. Monetary normalization uses `Decimal`, preserves the raw value and reports the transformation; it supports signs, parentheses, CR/DR suffixes, currency marks, standard and Indian grouping, and European decimal commas. Ambiguous separators are left unnormalized for review. Date parsing does not guess between ambiguous day/month order.

Document type and task relevance are separate. Bank statements and bank books are marked as candidate transaction evidence; service agreements with monetary clauses are classified as supporting contractual evidence, not bank transaction evidence; invoices and financial statements receive distinct purposes. Unknown identity, missing expected fields, ambiguous headers/dates, formula cache gaps, and OCR/table uncertainty request review. Row-width/reader limits and missing table structure yield `PARTIAL`; parser errors yield `FAILED`; unknown input formats yield `UNSUPPORTED`; uncertain but readable results can return `REVIEW_REQUIRED`.

Validation covers duplicate/missing headers, row-width consistency, ambiguous date/amount candidates, simultaneous debit and credit values, and running/opening/closing balance arithmetic when the source columns permit. Balance checks report arithmetic consistency only and do not validate transaction legitimacy or approve an audit conclusion.

### Files changed

- `audit_agent/tools/document_intelligence.py` — contracts, format adapters, field normalization, classification/relevance and validation.
- `audit_agent/tools/pdf_reader.py` — adds PDF table bounding boxes and OCR word-line coordinates where the existing engines expose them.
- `audit_agent/platform/services.py` — authorized evidence-scoped document intelligence service method.
- `audit_agent/agent/engagement_assistant.py` — consumes structured results in bounded, engagement-scoped chat context and evidence references.
- `tests/test_document_intelligence_pipeline.py` — focused adapter and contract fixtures.
- `tests/test_stage1_security.py` — evidence access and assistant-context integration coverage.
- `BACKEND_REPORTS.md` — this consolidated Phase 2.3 record.

No frontend, schema, reconciliation calculation, dependency, report, workpaper, or user evidence was intentionally changed by this implementation. No Git operations that stage or commit changes were performed. Pre-existing working-tree changes and generated outputs were preserved.

### Tests and actual results

New focused pipeline suite:

```bash
python3 -m unittest tests.test_document_intelligence_pipeline -v
```

Result: **16 tests passed**. Coverage includes real multi-sheet XLSX and multi-row headers; repeated headers and source cell references; missing and mocked cached formula values; amounts/signs/locales and ambiguous dates; DOCX heading/table and contract relevance; multi-page PDF table/page locations; real scanned multi-page PDF OCR; OCR confidence/coordinates; CSV ambiguity and malformed rows; JSONL and malformed JSON; XLS/XLSB adapter contracts; unsupported PPTX; size bounds; balance arithmetic; and JSON serialization.

Scoped evidence/assistant integration checks:

```bash
python3 -m unittest tests.test_stage1_security.Stage1ServiceTests.test_document_intelligence_service_preserves_evidence_identity_and_access_scope tests.test_stage1_security.Stage1ServiceTests.test_engagement_assistant_injects_one_and_multiple_selected_evidence_contexts tests.test_stage1_security.Stage1HttpFallbackTests.test_engagement_assistant_auth_evidence_and_session_isolation -v
```

Result: **3 tests passed**.

Complete suite:

```bash
python3 -m unittest discover -s tests -v
```

Result: **197 tests in 89.405s — OK (skipped=1)**. The skipped test covers behavior when Tesseract is absent; Tesseract is installed in this runtime.

Changed Python files compiled successfully:

```bash
python3 -m py_compile audit_agent/tools/document_intelligence.py audit_agent/tools/pdf_reader.py audit_agent/platform/services.py audit_agent/agent/engagement_assistant.py tests/test_document_intelligence_pipeline.py tests/test_stage1_security.py
```

`git diff --check` passed.

### Material limitations

- The environment has no genuine XLSB or legacy XLS workbook fixture. Their adapter contracts were tested with fixture workbook views and required libraries are installed, but end-to-end extraction against a genuine XLSB/XLS file was not verified in this run.
- XLSB/XLS value-only adapters cannot expose formula/cached-value/number-format metadata. The XLS loader retains its existing whole-workbook load behavior; its file-size limit applies before parsing.
- `.xlsm` is supported by the structured reader when called directly through openpyxl, but `.xlsm` remains outside the existing evidence upload allowlist.
- Native PDF table extraction with bounding boxes requires pdfplumber, which is not installed. The live local path used pdftotext and OCR; PDF table reconstruction without a table-capable engine is marked partial/review rather than claimed complete.
- OCR quality remains language/image dependent. Scanned-image text and table alignment require human review; OCR coordinates are included only when supplied by the existing Tesseract output.
- Extraction results are recomputed for a later chat turn because they are not persisted in the existing schema. Each current assistant turn is bounded and avoids duplicate structured parsing within a deterministic reconciliation turn.
- PPTX input remains unsupported. No model-based or cloud extraction path was added.

## Phase 2.3 Targeted Fix — Document Inspection Misrouted to Reconciliation

### Confirmed root cause and routing stage

The scoped assistant's pre-agent routing checked whether the prompt contained `reconcil*` anywhere. That check ran after evidence staging and immediately before `AuditAgent.run_turn()`. As a result, a request saying “do not reconcile” entered `_run_deterministic_bank_reconciliation()` before model execution. With one selected workbook, the deterministic route correctly enforced its two-source guard and returned the misleading request for a bank book and bank statement. The `clarity` event's recommended tools were a static allowlist; they did not demonstrate that reconciliation executed.

The scoped Chat Workspace payload also omitted the selected capability. The Console path only encoded the capability as a prompt prefix, while the scoped chat request sent `prompt`, `evidence_ids`, and `session_id`. The UI now sends `task_mode` explicitly for both scoped request paths; the backend validates and uses that selection. No other concurrent frontend changes were altered.

### Fix

`EngagementAssistantService` now resolves task intent before the deterministic dispatch. Negated reconciliation language wins first; explicit positive reconciliation requests retain the existing deterministic two-source workflow; document inspection, summary, and financial extraction requests use the already staged structured extraction. The bank-statement document classification by itself does not select reconciliation. Capability modes are validated and map to task-specific tool availability, so the document-extraction mode excludes reconciliation tools. Planner recommendations remain informational and cannot select the deterministic reconciliation branch.

Document inspection returns only data present in the structured extraction: worksheet/table name, detected header row(s), extracted dimensions, headings, first five extracted rows, source row references, blank columns, placeholder/ambiguous headings, and heading-based financial-column descriptions. Blank source rows are omitted and the response says so. Heading descriptions are explicitly marked as inferred from labels, and extracted values remain source data rather than audit conclusions. A malformed blank spreadsheet cell exposed an `openpyxl` `EmptyCell` location issue; the adapter now derives cell coordinates from row/column indexes and safely reads optional number formats.

### Files changed

- `audit_agent/agent/engagement_assistant.py` — intent precedence, mode validation, task-specific tool filtering, and grounded document inspection response.
- `audit_agent/tools/document_intelligence.py` — robust source coordinates for empty XLSX cells.
- `audit_agent/web/server.py` — passes the validated request's `task_mode` into scoped turn preparation.
- `audit_agent/web/static/index.html` — adds the selected mode to both scoped assistant request payloads. This narrow frontend payload fix followed confirmation that the mode was missing.
- `tests/test_stage1_security.py` — nine routing/behavior regressions plus a scoped HTTP mode-forwarding regression.
- `BACKEND_REPORTS.md` — this consolidated record.

No reconciliation calculation, database schema, dependency, evidence, report output, or workpaper was changed.

### Verification

Focused command:

```bash
python3 -m unittest \
  tests.test_stage1_security.Stage1ServiceTests.test_single_bank_statement_document_inspection_does_not_reconcile \
  tests.test_stage1_security.Stage1ServiceTests.test_single_bank_statement_summary_does_not_reconcile \
  tests.test_stage1_security.Stage1ServiceTests.test_single_bank_statement_financial_extraction_does_not_reconcile \
  tests.test_stage1_security.Stage1ServiceTests.test_single_bank_statement_explicit_reconciliation_requests_ledger \
  tests.test_stage1_security.Stage1ServiceTests.test_two_sources_explicit_reconciliation_remains_available \
  tests.test_stage1_security.Stage1ServiceTests.test_explicit_do_not_reconcile_overrides_reconciliation_words \
  tests.test_stage1_security.Stage1ServiceTests.test_negated_reconciliation_disables_tools_without_document_inspection_task \
  tests.test_stage1_security.Stage1ServiceTests.test_document_extraction_task_mode_is_honoured_by_backend \
  tests.test_stage1_security.Stage1ServiceTests.test_generic_planner_recommendations_cannot_trigger_reconciliation \
  tests.test_stage1_security.Stage1HttpFallbackTests.test_scoped_assistant_http_respects_document_extraction_mode -v
```

Result: **10 tests passed**. The existing reconciliation SSE regression and scoped authorization/session integration regression also passed in the complete suite.

Full suite:

```bash
python3 -m unittest discover -s tests -v
```

Result on the final implementation: **207 tests in 90.452s — OK (skipped=1)**. The skip is the existing Tesseract-missing path; Tesseract is installed. The negated-reconciliation tool-removal regression is included in this final run.

Python compilation passed for `audit_agent/agent/engagement_assistant.py`, `audit_agent/tools/document_intelligence.py`, `audit_agent/web/server.py`, and `tests/test_stage1_security.py`. `git diff --check` passed. The modified inline frontend JavaScript was syntax-checked with `node --check` (two inline script blocks).

### Exact workbook verification

The stored `Client_A_-_Bank_Statement_April_-_August_2026_Both_in_Excel.XLSX` was read from its existing evidence copy and ingested into a temporary test database/evidence root; original project evidence and databases were not modified. The engagement-scoped turn selected `document_extraction` and completed with events `clarity`, `tool_start: read_document_intelligence`, `tool_result`, and `final`. It did not call Ollama or a reconciliation tool. The response identified worksheet `estatement`, header row 5, 16 columns, and 4,733 extracted data rows (4,734 including the header; fully blank source rows omitted). It returned the actual headings, first five extracted rows with source row references (rows 6 and 8–11), six columns blank across extracted rows, and seven blank/ambiguous placeholder headings. Column descriptions were limited to label-based interpretations, with date/balance semantics explicitly left for confirmation.

The separate two-file explicit reconciliation regression still runs `multi_pass_reconcile` and returns a completed result. A one-file explicit reconciliation request still asks for the second ledger/book source. No reconciliation calculations were altered.
