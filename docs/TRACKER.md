# GenesisAI — Development tracker (authoritative)

Status words:
- **Done**: built and tested on generated data and a real client file.
- **Partly done**: works, with known limits.
- **Not started**

A capability is not marked Done just because its code exists.

| Phase | Capability | Status | Evidence |
|---|---|---|---|
| 0 | Architecture assessment | Done | `docs/ARCHITECTURE_ASSESSMENT.md` |
| 1 | Model gateway: local first, Gemini/Grok/OpenAI-compatible adapters, zero-spend guard, privacy gate, retries, fallback, structured output, usage log | Partly done | `genesis/gateway.py`; `tests/test_genesis_team.py` (privacy, zero-spend, structured output, no-model). The external adapters have not been called against a live API, because that needs a key and your approval. |
| 1 | Model benchmark on identical cases | Partly done | `Gateway.benchmark()` exists; not yet run on the installed models (it is slow and heats the Mac) |
| 1 | Task contracts, statuses, execution engine (dependencies, at most 2 in parallel, retries, cancel, history) | Done | `genesis/contracts.py`, `genesis/engine.py`; engine and per-engagement history tests |
| 2 | Engagements, evidence repository, isolation | Done (existing) | `platform/`; existing tests |
| 2 | Agent run history per engagement | Done | `genesis.sqlite3` in the engagement's folder; isolation test |
| 3 | Statement recognition, framework (Ind AS / IFRS / NFRS / AS / US GAAP) with confidence, currency, period | Done | Generated statements under 3 frameworks; real file: Ind AS, high confidence |
| 3 | Face-to-notes mapping and tracing | Partly done | Real file: 42 of 45 face lines traced. Roll-forward notes (PPE, investments) are matched by figure, not by component. |
| 4 | Financial statement agent; variance agent (horizontal, common-size, 8 ratios, significance); data agent; standards agent; investigation agent; workpaper agent; quality reviewer | Done | Real file: 64 lines compared, 20 significant, 13 explained by breakdowns that add up, 388 checks re-performed |
| 4 | Reconciliation agent inside the team | Partly done | Existing engines; not yet a team contract |
| 4 | Chat connection | Done | `engagement_assistant._run_team_analysis`; prompt lab 485/487 |
| 5 | Excel workpaper with live formulas, a source cell per figure, and Summary (objective, scope, sources, method, assumptions, limitations, review status) | Done | `genesis/workpaper.py`; formula and source tests |
| 5 | Previous-year or firm template used as the format | Partly done | `genesis/template.py`, `genesis/xlformula.py`, reviewer `quality.review_template`; `tests/test_genesis_template.py` (12) and `tests/test_template_chat.py` (2). Generated ageing (xlsx and CSV data), lead schedule (text and date headings), pasted-TB working with SUMIF: all verified. Real files: formulas kept (2,228 of 2,228; 1,491 of 1,491; 26,842 of 26,842). Limits are listed under Known limits. |
| 5 | Word and PDF output from the team | Not started | Existing writers in `output/` can be connected |
| 6 | Lessons with approval (existing); workpaper preferences applied in later tasks | Partly done | `agent/learning.py`; preferences not yet applied to the team's workpaper |
| 6 | Standards catalogue (numbers and titles only, with issuer) | Done | `genesis/standards_catalogue.json`. It holds no standard text, so no reference is invented. |
| 7 | Tax-law checks (TDS rates, 40A(3), Schedule II) | Not started | 4 planted errors in the new-areas lab still missed |
| 7 | Controlled tool creation | Not started | — |
| 8 | End-to-end acceptance tests 1–8 | Partly done | Tests 1, 2, 5, 7 and 8 are covered by automated tests on generated data. Tests 3 and 6 rely on existing workspace tests. Test 4 is covered by generated templates, through the team and through the chat. |

## Latest check results (27 Dec 2026)

| Check | Result |
|---|---|
| New agent team tests | 13/13 |
| Template roll-forward tests | 12/12, plus 2/2 through the chat |
| Prompt lab | 485/487 (same 2 Word/PDF misses as before) |
| Data lab | 176/176 files, 0 new raised, 240/240 routed |
| New-areas lab | 47/51 (the 4 law-knowledge misses) |
| Real FS file | Full team run in about 22 s, no model needed |

## Next priorities

1. Tax-law knowledge checks.
2. Template format on a real pair of last year's working and this year's client data (none in the workspace yet).
3. Word and PDF from the team.
4. Workpaper preferences learned and applied.
5. Benchmark the installed models.

## Known limits: template format

- Two-row headings are read when the upper row is a row of group headings. Deeper headings are not tested.
- Formulas using functions outside the evaluator's set (for example VLOOKUP, INDEX, OFFSET) are kept. The reviewer cannot re-compute them, so they are listed as open; Excel recalculates them on opening.
- New rows are added to a listing only when at least half of last year's items, and at least two, match this year's data. Otherwise nothing is added and the reason is noted.
- Merged-cell layouts are re-merged after an insertion. Charts and pivot tables are not adjusted.
