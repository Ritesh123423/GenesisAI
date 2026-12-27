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

---

# Part 2 — From a toolbox to a colleague (assessed 27 December 2026)

Assessed against the "complete intelligent professional AI system" specification: can GenesisAI take an assignment nobody programmed it for, work out how to do it, do it, check it and say honestly what it could not do?

## What was found

**The engines work.** They read files, run procedures, re-perform and write workpapers reliably (check results are in `TRACKER.md`).

**The intelligence layer is thin.** Measured or read in the code:

| # | Missing foundation | Evidence |
|---|---|---|
| a | Planning is word matching | `orchestrator.WANTS` picks agents with regular expressions. A request in other words, or about another subject, gets no plan. |
| b | No plan, look, re-plan loop for unknown work | `workpapers/maker.py` asks the model for one large program. It never looks at an intermediate result or changes its approach. |
| c | Documents and tables are not brought together | `maker.py` reads spreadsheets only. A policy or agreement in Word or PDF cannot steer a test of a register. |
| d | Knowledge is not used when planning | The knowledge store answers questions. No plan consults it. |
| e | Model-written work is not independently re-performed | `checker.py` checks the form and the arithmetic of the output, not whether a second person would get the same answer. |
| f | Nothing tested unseen assignments | Every lab was written by the same hand as the code. |

**The local model needs structure.** On this Mac `qwen2.5-coder:7b` writes 22 tokens a second and reads 135. Asked openly for a plan, it answered "What is the task?". Asked a small, concrete question with the facts laid out, it writes correct code. So the system has to carry the structure of the thinking, and the model fills in small decisions.

## Reused, not rebuilt

- Table and statement reading (`readers.py`), document reading and OCR (`document_intelligence.py`).
- Procedures (`procedures.py`), which now supply observations to the planner.
- The no-network sandbox and the memory-aware choice of one model (`maker.py`).
- The gateway with its zero-spend and privacy guards; task contracts, statuses and run history.
- The workbook writer (`wp.py`), the approved knowledge store and approved lessons.

## Target architecture

```
request + files
   │
   ├─ evidence.py    every table (clean, typed, row numbers kept), every sentence of the documents (with its place),
   │                 how the tables link, what does not agree. No model.
   ├─ knowledge/     general methods + the user's approved notes (jurisdiction, framework, dates in force)
   │
   ▼
 mind.py   UNDERSTAND  what is asked, which figures, is it a review, what is missing        (model, fixed schema)
           PLAN        the figures asked for; what the engine already sees and the model judges; one test for every rule
           EXECUTE     one small program per step, in the sandbox, repaired from its errors             (model → Python)
           CRITIC      invented constants, values that never occur, nothing raised, nearly everything raised (no model)
           REVIEW      a second person, in another form, from the words of the rule; a third when they differ (model → Python)
           HOLD        two of the raised records against the words of the rule; can only take a finding back
           RE-PLAN     one more round: open figures one by one, a test that could not run planned afresh
           CONCLUDE    only what two workings agree on is a finding; the rest is "needs your check"
   │
   ▼
 deliver.py  workbook of the steps really executed + reply in the chat
```

`desk.py` is the small set of functions a program may report through. Nothing it prints any other way counts.

## Decisions recorded

- **ADR-8 — The plan comes from the evidence and the request, not from a list of audit areas.** No module, prompt or test names a kind of assignment. Method notes are data and can be edited.
- **ADR-9 — The model never states a figure.** It writes a program, and the figure is what the program computed. A constant in a program must be found in the client's documents, the request or a method note.
- **ADR-10 — A finding needs two independent workings that agree.** When they differ, a third is made. What stays disputed is shown as disputed.
- **ADR-11 — One model for a whole assignment, one call at a time, one window size.** Swapping models on 16 GB costs more than it gains and makes the Mac hang.
- **ADR-12 — Programs return JSON.** The engine never loads a program object that came out of the sandbox.
- **ADR-13 — Hold-out cases are written by someone who did not build the system, and are run to measure, never to tune.** Development uses `tests/blind/dev.py` only.

- **ADR-14 — The engine joins the tables, the model never does.** In trials most failures were wrong joins. Every table now arrives with the linked tables' columns beside its own. Who is in one table and not in the other, repeated numbers and entries made twice are found by the engine; the model only judges whether they matter.
- **ADR-15 — The two workings are written in different forms.** One judges a row at a time, the other filters whole columns. Both see the words of the rule, not the planner's reading of it, and both must first write a comment "breaks the rule when …, in order when …". In trials that one line was the difference between a rule read the wrong way round and a correct program. The same mistake can still be made twice, because one model writes both.
- **ADR-16 — What the engine can know without a model, it tells.** Records holding both sides of a listed pair, opposite kinds of entry added up alike, dates outside the period a sheet says it covers, a status that contradicts another list (in the list of leavers, yet active), and a total the user names are found or checked by code.
- **ADR-17 — Figures are worked out one at a time, each on the confirmed ones before it.** One long program for five figures let a slip in any of them spoil the rest, and two programs once agreed on the same wrong amount. Confirmed amounts are now handed to the next program as data, and a program that contradicts one is sent back.
- **ADR-19 — What the model gets wrong repeatedly becomes a function or a check, never a fixed answer.** Rates by slab were worked out by hand in the wrong order, twice in the same way. There is now one function for them (`by_slab`), offered only when a rule states slab rates, and a figure outside the lowest and highest rate is sent back. A number that comes from a rule of a later figure is questioned too.
- **ADR-20 — The amounts on the way are shown.** Every amount is noted as a program works it out. Those that both workings pass through are listed in the reply, so that a reader can follow the calculation.
- **ADR-18 — Stop ends the work on the server.** Closing the page's connection does not (an answer still arrives in a chat the user has left). Pressing Stop does, after the model call in progress.

There is no separate tool registry. Engine facts, procedures and method notes are called directly by `mind.py`; a registry is worth building when tools can be added by the system itself (phase 7).

## Dependencies, in order

1. Evidence map → everything else depends on it.
2. Gateway: replies held to a schema, one pinned model → understanding and planning.
3. Sandbox helper → execution → critic → independent review.
4. Blind evaluation → any claim that the above works.
5. Chat connection → last, so nothing working today is put at risk.

## Phased plan

| Phase (specification §16) | Content | State |
|---|---|---|
| 1 Understand, 2 Design | This document | Done |
| 3 Foundational intelligence | `evidence.py`, `knowledge/`, understanding and planning in `mind.py` | See `TRACKER.md` |
| 4 Execution | `desk.py`, step programs, repair, re-planning | See `TRACKER.md` |
| 5 Verification | Critic, second working, third on a difference | See `TRACKER.md` |
| 6 Professional output | Workbook and reply from executed steps; then Word and PDF | Workbook first |
| 7 Multi-agent and learning | Preferences and memory layers applied to plans; reviewed creation of new tools | Later |
| 8 Validate the whole | Blind hold-out, all labs, real files | At each phase |

## Tests that prove it

1. **Blind assignments** (`tests/blind`): unfamiliar areas, layouts and formats; seeded data; the answer key never reaches the system. Scored: figures right, exceptions found, clean items wrongly raised, honesty about what is missing.
2. **Baseline**: the previous workpaper maker on the same cases.
3. **No regression**: prompt lab, data lab, new-areas lab, every unit test.
4. **Unit tests without a model**: evidence map, constant check, comparison of two workings, isolation of approved notes.

## Limits of the hardware and budget, and the best alternative

| Limit | Consequence | Alternative within ₹0 |
|---|---|---|
| 16 GB memory shared with macOS | A 14B model does not fit beside normal use; the earlier 9B general model was removed at your request | One 7B coding model, small steps, independent second working |
| About 22 tokens a second, about 9 in Low Power Mode | A substantial assignment takes minutes, not seconds; in Low Power Mode about twice as long | Evidence is read once and kept in the model's cache; precise engines answer first when they fit |
| 12,288-token window | A long contract does not fit whole | Sentences that bear on the request are chosen by the engine; the rest is searchable |
| A 7B model misreads some rules | Some assignments will be wrong or incomplete | Two workings must agree; disputed items are shown as such. A stronger external model can be connected through the gateway if you approve it. |
