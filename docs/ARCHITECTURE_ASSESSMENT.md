# GenesisAI — Architecture assessment (Phase 0)

Assessed 27 December 2026 against the Master Autonomous AI Development Specification. Based on reading the code and running it, not on what classes exist.

## What already works (kept as is)

| Area | Where | State |
|---|---|---|
| Engagements, users, organisations, members, evidence, workpapers, audit log | `platform/db.py`, `platform/services.py`, `platform/auth.py` | Working. SQLite. Evidence is scoped per engagement, and access is checked per user. |
| Document inventory, indexing, search | `platform/documents.py`, `agent/document_index.py`, `agent/retrieval.py` | Working |
| Reading any workbook as statements and tables, with a source cell on every figure | `workpapers/readers.py` | Working. Format-independent; tested on 176 generated files and real client files. |
| Audit team procedures (ledger, amortisation, TB, balances, arithmetic, reconciliation, tie-out) | `workpapers/procedures.py` | Working. Chosen by the shape of the data, never by account names. |
| Model-written working papers (coder model in a no-network sandbox, with a checker) | `workpapers/maker.py`, `workpapers/checker.py` | Working. Slow on a 16 GB Mac. |
| Engines: bank reconciliation, GST, leases, sampling, data analysis, loan and agreement review, OCR | `tools/`, `finance/`, `data/` | Working |
| Chat routing and request reading | `agent/engagement_assistant.py`, `agent/request_reader.py`, `agent/task_router.py` | Working. 485 of 487 test messages route correctly. |
| Lessons taught in chat, applied only after approval and scoped to the engagement | `agent/learning.py` | Working |
| Versioned knowledge store (FTS5) with approval states | `agent/knowledge.py`, `agent/rag.py` | Working |
| Model settings and health | `agent/model_runtime.py`, `agent/ollama_client.py` | Working, Ollama only |

## Gaps against the specification, by priority

1. **The model layer was Ollama-only.** There was no provider-neutral gateway, zero-spend guard, privacy gate, task-based routing, usage log or benchmark. *Now built: `genesis/gateway.py`.*
2. **No structured agent contracts or persistent task history.** The "agents" were functions in a list. *Now built: `genesis/contracts.py`, `genesis/engine.py`.*
3. **No financial statement intelligence.** There was no recognition of the framework, statement kind or currency, no face-to-notes mapping, variance or ratio analysis, or driver investigation. *Now built: `genesis/fs_intel.py`, plus the agents in `genesis/agents.py`.*
4. **No independent reviewer that re-performs work from the original files.** *Now built: `genesis/quality.py`.*
5. **No central orchestrator that plans from the objective and the evidence.** *Now built: `genesis/orchestrator.py`, connected to the chat in `engagement_assistant._run_team_analysis`.*
6. **Not yet built:**
   - user-template understanding (a previous-year workpaper used as the format);
   - workpaper preferences learned and applied;
   - tax-law knowledge (TDS rates, 40A(3), Schedule II);
   - controlled tool creation;
   - Word and PDF output from the agent team;
   - a frontend view of agent progress beyond status lines.

## Decisions recorded

- **ADR-1 — Figures come only from Python.** The model may only explain. Any number in its explanation must match a figure in the evidence, or the explanation is dropped.
- **ADR-2 — External providers are off by default.** One can be used only when all four conditions hold:
  1. it is enabled;
  2. it is confirmed free (the zero-spend guard);
  3. its key is present;
  4. for client evidence, the engagement is approved for that provider.

  The usage log records sizes and outcomes, never prompt text.
- **ADR-3 — One model call at a time; at most two agents run in parallel.** A local model is used only if it fits within 60% of RAM. This keeps a 16 GB Mac from swapping and heating up.
- **ADR-4 — "Verified" is the reviewer's verdict, not a completion flag.** It means the reviewer re-performed the figures, formulas, thresholds, driver sums and references from the original files and found no error. Work that could not be finished is reported as *partially completed*, with the open items listed.
- **ADR-5 — The agent team takes statement analysis first.** If the files hold no statements it can read, the request falls back to the model-written working paper. Nothing existing was removed.
- **ADR-6 — Originals are never touched.** Runs work on copies in a private temporary folder.
- **ADR-7 — A template is rolled forward, never rebuilt.** Last year's workbook is copied, and only the following change:
  1. figures, filled from this year's data with a source for each;
  2. headings and dates, moved one year;
  3. rows for new items, inserted with the pattern row's formats and formulas, with every reference shifted;
  4. data sheets, refilled.

  A figure without a source is left blank and shaded, never carried. Conclusions, remarks and sign-offs are marked for this year, with last year's words in a comment. The reviewer re-reads every filled figure from the original files and checks that every formula is still a formula. It computes the formulas with its own evaluator and agrees totals to the client's totals. An error that comes only from a blank left for a missing figure is an open item, not a reviewer error.
