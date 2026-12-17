# GenesisAI — Complete System & Web Workspace Documentation

**Project Location:** `/Users/apple/Documents/audit-agent`  
**Local Web URL:** `http://127.0.0.1:8787`  
**Local LLM:** Ollama (`qwen2.5:3b`)  

---

## 1. Overview

**GenesisAI** is a local, privacy-first **Agentic AI Audit & Reconciliation Workspace** designed for financial, compliance, and operational audit automation. It combines:
- A **Claude / Antigravity-style Web UI** running on `localhost` with real-time Server-Sent Events (SSE) streaming.
- A **Multi-Step Agentic AI Core** powered locally by **Ollama (`qwen2.5:3b`)**, enhanced with **Harness² Clarity**, **Local Playbook RAG**, and an **Immutable Audit Trail**.
- **Deterministic Audit & Reconciliation Tools** for evidence collection, PDF reading, tabular parsing, data cleaning, statistical & Benford's Law anomaly detection, 3-pass & custom reconciliation, and formula-driven Excel / PDF report generation.

---

## 2. How the System Works (End-to-End Flow)

1. **User Input & File Attachment (Web UI)**  
   - The user types an audit request in the composer or drops/attaches `.pdf`, `.csv`, `.xlsx`, `.json`, or `.jsonl` files into the active workspace (`POST /api/upload`).
2. **Harness² Clarity + Local RAG (`audit_agent/agent/harness2_clarity.py`, `audit_agent/agent/rag.py`)**  
   - `Harness2ClarityEngine.clarify_prompt(...)` resolves target files in the active workspace, retrieves relevant audit playbooks from `knowledge_base/` via TF-IDF (`LocalAuditRAG`), loads persistent lessons from `audit_output/EXPERIENCE.md`, and builds an explicit execution brief + recommended tool sequence.
3. **Execution (Fast-Path or Ollama ReAct Loop)**  
   - **Fast-Path (`_run_fast_fallback` in `server.py`)**: Clear 2-file reconciliation requests run `multi_pass_reconcile` + `generate_excel_workpaper` deterministically in under 1 second.
   - **Agentic ReAct Loop (`AuditAgent` in `loop.py` / `server.py`)**: `qwen2.5:3b` (`keep_alive: "15m"`, `num_ctx: 4096`, `45s` timeout) plans and invokes tools via Ollama `/api/chat` (with a JSON-block fallback parser in `ollama_client.py`).
4. **Live SSE Streaming & Persistence**  
   - Every event (`clarity`, `status`, `tool_start`, `tool_result`, `final`) streams live to the browser and is **immediately persisted** to:
     - `audit_output/conversations/<session_id>.json` (Chat History)
     - `audit_output/audit_trail.jsonl` (Immutable Audit Trail with SHA-256 result hashes)

---

## 3. Web Interface Features (`audit_agent/web/static/index.html`)

- **Warm Light Claude-Style Default Theme + Dark Mode Toggle (`☀ / 🌙`)**: Persisted in `localStorage`.
- **Collapsible Left Sidebar (`☰`)**:
  - **Recent Chats**: Create (`+ New Chat`), switch between saved sessions, or delete (`✕`). Automatically restores the active conversation on page refresh.
  - **Workspace & Evidence Files**: Switch workspace directory (`Set`), click any file to attach it to the chat composer, or delete files (`✕` -> `POST /api/evidence/delete`).
  - **Ollama Status & `⚡ Run Auto-Audit`**: Shows live `qwen2.5:3b` readiness and triggers the offline audit pipeline.
- **Center Chat Column**:
  - **Antigravity-Style Collapsible Dropdown (`▸ Thought & Used N skills`)**: Groups the Clarity plan and all tool calls cleanly without clutter; click to expand arguments and JSON results.
  - **Inline Clickable Download Cards & Links**: Renders `[Download Report](/api/download?name=...)` as styled download buttons plus dedicated download bars below tool outputs.
  - **Drag-and-Drop + `+` File Attach**: Upload and attach evidence directly in chat.
- **Slide-Over `Reports & Data` Drawer**:
  - **Reports**: Lists generated `.xlsx`, `.pdf`, and `.md` files with **Preview** (for `.md`) and **⬇ Download** buttons.
  - **Datasets**: Shows in-memory loaded datasets and row counts with **Inspect Rows**.
  - **Audit Trail**: Displays recent events from `audit_trail.jsonl`.

---

## 4. Audit & Reconciliation Capabilities (`audit_agent/tools/`)

| Module | Tool(s) | Capabilities |
|---|---|---|
| `collector.py` | `collect_evidence` | Recursively scans directories, classifies evidence types, and computes **SHA-256 chain-of-custody hashes**. |
| `pdf_reader.py` | `read_pdf` | Extracts text, tables (`pdfplumber`/`pypdf`/`pdftotext`/pure-Python fallback), invoice/PO numbers, dates, amounts, and emails. |
| `parser.py` | `parse_tabular_file`, `parse_unstructured_text` | Parses `.csv`, `.tsv`, `.json`, `.jsonl`, `.xlsx` (via `openpyxl`), plus `key_value`, `line_items`, and `log_entries` text. Excel parsing scans the first 50 rows for transaction headers, selects the strongest populated sheet, creates unique names for blank/repeated headers, and records original workbook row numbers. |
| `cleaner.py` | `clean_dataset` | Normalizes headers to `snake_case`, parses currency (`"$1,250.00"`, `"(320.00)"`), standardizes dates to `YYYY-MM-DD`, drops empty rows, removes exact duplicates, and generates a **Data Quality Report**. |
| `analyzer.py` | `profile_dataset`, `detect_duplicates`, `detect_anomalies`, `reconcile_datasets`, `multi_pass_reconcile`, `custom_reconcile`, `audit_sample` | Statistical profiling; composite-key duplicate detection; Z-score outliers, round-dollar & weekend posting checks, **Benford's Law** chi-square test. Reconciliation normalizes dates and signed debit/credit movements; pairs unique identifiers from reference columns or narration; performs mutual-best date/amount matching within a configurable window; compares unique N-way subsets (default 6, bounded at 12) for batch/bulk entries; checks repeated voucher totals, bank returns/reversals, and book-side cancellations; partitions mixed-account data by account suffix when possible; and leaves fuzzy, ambiguous, date-shifted, and grouped allocations visible for review. It excludes opening/closing control rows from transaction counts and reports source movement, opening/closing variances, and bank running-balance breaks. |
| `reporter.py` | `generate_excel_workpaper`, `generate_pdf_report`, `generate_audit_report` | Generates descriptive, slug-named `.xlsx` workpapers (merged group headers, dynamic Book/Bank column mapping, signed amounts, guarded `Status` formulas, `=SUM`/`=COUNTIF`/`=COUNTA` KPIs, source worksheet/header metadata, movement/control-balance totals, `Grouped_Reconciliation`, `Balance_Check`, `Queries`, `Amount_Mismatches`, `Not_Found_Book`, and `Not_Found_Bank`), `.pdf` reports, and `.md`/`.json` workpapers. |
| `registry.py` | `run_python_analysis` | Executes restricted, safe Python analysis (`math`, `statistics`, `collections`, `datetime`, `re`) over loaded `datasets`. |

---

## 5. Web Backend API Endpoints (`audit_agent/web/server.py`)

- `GET /` — Serves the GenesisAI single-page Web UI (`index.html`).
- `GET /api/health` — Returns Ollama health, `qwen2.5:3b` status, active workspace, and loaded datasets.
- `GET /api/evidence` — Lists evidence files in the active workspace.
- `POST /api/upload` — Uploads base64-encoded files into the active workspace.
- `POST /api/evidence/delete` — Deletes a file from the active workspace and logs to the audit trail.
- `POST /api/workspace` — Switches the active workspace directory.
- `POST /api/chat` — Streams SSE events (`clarity`, `status`, `tool_start`, `tool_result`, `final`, `error`) and persists the session.
- `POST /api/auto-audit` — Runs `run_automated_audit(...)` offline on the active workspace.
- `GET /api/sessions` | `GET /api/session?id=...` | `POST /api/sessions/new` | `POST /api/sessions/delete` — Manage persistent chat sessions.
- `GET /api/reports` | `GET /api/report?name=...` | `GET /api/download?name=...` — List, preview, and download generated `.xlsx`, `.pdf`, and `.md` reports.
- `GET /api/dataset?name=...` — Inspect columns and sample rows of a loaded dataset.
- `GET /api/trail` — Read recent entries from `audit_trail.jsonl`.

---

## 6. Project Structure & CLI Commands

```text
/Users/apple/Documents/audit-agent/
├── audit_agent/
│   ├── agent/          # ollama_client.py, loop.py, prompts.py, harness2_clarity.py, rag.py, sessions.py, audit_trail.py
│   ├── tools/          # collector.py, pdf_reader.py, parser.py, cleaner.py, analyzer.py, reporter.py, registry.py
│   ├── web/            # server.py, static/index.html
│   └── cli.py
├── knowledge_base/     # Local RAG audit & reconciliation playbooks (.md)
├── sample_audit_data/  # Default evidence workspace
├── audit_output/       # Generated .xlsx/.pdf/.md reports, conversations/, EXPERIENCE.md, audit_trail.jsonl
├── vendor/harness2/    # Cloned google-research/harness2 reference repo
└── tests/              # test_audit_agent.py (unittest suite)
```

### CLI Commands
```bash
cd /Users/apple/Documents/audit-agent

# Start the Web UI on http://127.0.0.1:8787
python3 -m audit_agent web --host 127.0.0.1 --port 8787 --workspace ./sample_audit_data

# Check Ollama & qwen2.5:3b status
python3 -m audit_agent check

# Run unit & integration tests
python3 -m unittest discover -s tests -v

# Run offline automated audit pipeline
python3 -m audit_agent --output ./audit_output auto-audit --input ./sample_audit_data
```
