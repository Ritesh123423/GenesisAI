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
| 1 | One door to every model: chat, workpaper writer, assignment layer, settings and portal all go through `genesis/gateway.py`. One local model (a setting, `qwen2.5-coder:7b` unless changed), at most 9B, never two in memory, window at most 8,192, five minutes in memory, out at once after work on files; refused with the reason when the Mac has too little free memory | Done | `tests/test_one_gateway.py` fails when any other module can reach a model. Real run on the 7B model: one model in memory, none left after the job |
| 1 | External provider slot: off by default, switched on under Administration, Local model, per engagement; it gets column headings and up to 5 rows with names and identifying numbers replaced, never a file | Done, never used with a real provider | `Outline`, `outgoing` in the gateway; tests with a stand-in provider only (no key, nothing was sent anywhere) |
| 2 | Planner: any wording (English, Hindi, Hinglish) about attached files becomes a checked plan (what is wanted, each wish in the user's words, ready-made checks to run, sheets with their columns, looks, one question when unclear). The model sees headings and at most 5 rows. The ready-made checks are tools it chooses from; checks the program reads by itself still run without the model | Done; scored on unseen requests in phase 7 | `genesis/planner.py`, `agent/planned_work.py`, `genesis/knowledge/layouts.json`; `tests/test_planner.py` (scripted model). On 9 practice requests with the real 7B model the plans were usable; the 30 unseen requests are phase 7 |
| 3 | Code runner: a table no ready-made check makes is worked out by a program. What follows from the plan by itself (differences, shares, sums per customer or month, bands of days, conditions, repeated entries) the program writes; a rule in words is read by the model into tests, never code; only what is left is Python written by the model. It runs in the macOS sandbox: no network, 120 seconds, only the uploaded files readable, only the output folder writable. An error goes back to the model up to 3 times, then the reply says what failed. Every figure is worked out a second time from the file; one that cannot be is marked and reported | Done on this Mac; on a computer without the macOS sandbox it says so and makes no table | `genesis/rules.py`, `runner.py`, `tracing.py`, `paper.py`, `sandbox.py`; `tests/test_code_runner.py` (scripted model, real sandbox). Real 7B model: 9 practice requests in English, Hindi and Hinglish through the whole chat |
| 4 | Checker on every result, whatever engine made it: the totals of the finished workbook are looked up in the attached files (file, column, rows) or added up again; broken formulas are found; every wish of the message has to be answered by a part of the plan (what nothing answers goes back to the planner once, then it is reported); order, number of rows and forgotten rows; looks and charts are read back from the file. What does not hold makes the reply Partial and stands first. Results are stored beside the formulas, so a phone shows the totals | Done. The judgement whether a wish is answered is the 7B model's where the words leave it open: 13 of 14 trial cases right | `genesis/checker.py`, `completion.py`; `tests/test_checker.py` |
| 5 | Corrections through the planner: a follow-up in any wording (English, Hindi, Hinglish) about the last workbook is read against that workbook. What is certain (colours, a row and its figure, undo) needs no model; the rest the 7B model reads into looks, single figures or texts, names and changes of the table, and every entry is held against the message, the workbook and the files. The plan is changed and only the tables it touches are worked out again. A figure that is one cell of the file is put right in the program's copy; a figure given for a sum of many entries stands, and the reply is Partial and says what the file adds up to. The Revision log gets the date, the words, old and new value, and every figure that followed; the totals are held against the files again | Done; scored on unseen requests in phase 7 | `genesis/followup.py`, `genesis/amend.py`, `planner.revise`, `agent/paper_corrections.py`; `tests/test_amend.py`, `tests/test_corrections.py`. Limits: one change of a table takes 10 to 60 seconds; workbooks of the ready-made checks can get other looks, figures and checks, but not other columns worked out |
| 6 | `.xlsb` workbooks load as tables on every path: the chat, `parse_tabular_file` (now also for lists without dates or transactions, in every Excel format) and datasets, where a hidden sheet is named as hidden. The exact cash and bank request of the brief on a generated `.xlsb` with 4 bank accounts gives one row per account, per books, per statement, per confirmation (blank to fill in), difference, Ind AS 7 class, W/P ref, remarks and a green header, with both totals held against the file | Done; run on the real 7B model and in the tests with a scripted one | `data/loader.py`, `platform/datasets.py`, `tools/parser.py`; `tests/test_xlsb.py`, `tests/xlsb_file.py`. Limits: the class of a cash credit account needs the auditor's judgement and is named for checking; the class of a deposit needs its start date, which the file does not hold |
| 7 | Proof: 52 requests in English, Hindi and Hinglish (30, then 12, then 10 more) on 14 made-up files, asked of the real 7B model; the right figures are worked out from the lists without the application | Measured. **First try, unseen: 7 of 30, 4 of 12 and 3 of 10 fully right**, 16 more partly right; 7 wrong or incomplete replies said Completed. After the causes were fixed in general code, all 52 come out right when asked again, which no longer counts as unseen. A new wording can still go wrong; how often on the present code is not measured | `benchmark/UNSEEN.md` (requests and all scores), `benchmark/unseen.py`, `benchmark/unseen_files.py`, `tests/test_unseen_requests.py` (no request may stand in the code), `tests/test_third_set.py` |
| 3 | Charts (pie, bar, line) drawn by the program from a finished table; interest runs with the days overdue; "moved by" means up or down | Done | `genesis/paper.py`, `planner.py`; tests |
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
| 7 | Checks from law and the client's own rules, without a model: Schedule II depreciation (SLM and WDV), PF, ESI, professional tax, net pay, section 40A(3), bills paid twice, GST credit and rates | Partly done | `workpapers/audits.py`, `workpapers/checks.py`; `tests/test_checks_and_status.py`; benchmark 55 of 55. **TDS has no check yet.** |
| 7 | Status earned, not claimed: Completed only when an engine stands behind every part of the message; what is missing is named first | Done | `agent/completion.py`, `workpapers/asked.py`; tests. On 13 unseen questions one false Completed was left (cause fixed); see `benchmark/REPORT.md` |
| 7 | Full review: a broad request ("analyse everything and prepare the workpapers", English, Hindi, Hinglish) classifies every file and runs every check that applies, without the model, into one workbook: index, one sheet per check, source file and row beside every line, "Not done and why" | Partly done | `workpapers/full_review.py`, `workpapers/pack.py`, `agent/task_router.py`; `tests/test_full_review.py` (22). Tested on made-up files only. On 50 broad wordings never tried before, 39 were read correctly the first time; the causes behind the other 11 are fixed |
| 7 | Analytical review: every line of the balance sheet and P&L against last year, amount and %, flagged above a limit the user can set (10% and Rs 1 lakh unless told otherwise) | Done | `workpapers/analytical.py`; tests, figures counted independently |
| 7 | Zip uploads, each file its own evidence; .xlsm | Done | `platform/archives.py`; tests for unsafe names, limits, damaged zips |
| 7 | One registry of file formats (`tools/formats.py`); slides (.pptx), emails (.eml) with their attachments as linked evidence, .html, .rtf, .md | Done | `tools/document_intelligence.py`, `platform/archives.py`; `tests/test_formats.py`. Outlook .msg is read only when the package extract_msg is installed; it is not, so that reader was tested with a stand-in only. .doc is refused with a request for .docx. Pictures inside slides are named, not read. |
| 7 | Corrections to a finished workbook from the chat: look, figure, missing check, limit or sample size, names, undo. Read without the model; the same Excel file is changed in place, a sheet "Revision log" keeps date, the user's words, what changed, old and new value, and every check that rests on a corrected figure is run again. One short question when the meaning is not clear | Done | `workpapers/corrections.py` (reads the message), `workpapers/revision.py` (changes the workbook), `workpapers/looks.py`, `agent/paper_corrections.py`; `tests/test_corrections.py` fails if the model is called. On 112 wordings asked once, 83 were handled as expected the first time and 12 would have reached the model; after general fixes 104 and none, the other 8 end in a question or in a reply worded differently from the one expected. Made-up files only. A workbook the model wrote gets the cell and its column totals changed, no check run again. |
| 7 | The preferences the page adds to every message ("... Engagement context: ... FY 2026 Q3") are taken off at the entry and given to the model only | Done | Before, they changed the result of 16 tests: finished single checks were marked "Not finished". The benchmark and the correction tests now send what the page sends. |
| 7 | Calculations on PDF statements, scanned invoices and loan agreements | Partly done | `workpapers/documents.py`, `tools/loan_review.py`; tests on generated documents only, not yet on a real client file |
| 7 | Controlled tool creation | Not started | — |
| 8 | End-to-end acceptance tests 1–8 | Partly done | Tests 1, 2, 5, 7 and 8 are covered by automated tests on generated data. Tests 3 and 6 rely on existing workspace tests. Test 4 is covered by generated templates, through the team and through the chat. |

## The assignment layer: work nobody programmed (specification "complete intelligent professional AI system")

Design and reasons: Part 2 of `ARCHITECTURE_ASSESSMENT.md`.

| Capability | Status | Evidence |
|---|---|---|
| Reads tables (hidden sheets, titles, totals, short and text-only tables) and the sentences of documents; links tables with differently written keys; finds unmatched rows, repeated numbers and double entries | Done | `genesis/evidence.py`; `tests/test_genesis_mind.py` |
| Understands the request, plans figures and one test for every rule, without a list of audit areas | Partly done | `genesis/mind.py`. Works on six practised kinds; **fails on most unfamiliar multi-rule work** (17/91, below). |
| Executes each step in the no-network sandbox and repairs its own programs | Done | `genesis/desk.py`; tests |
| Critic without a model: invented constants, values that never occur, nothing raised, nearly everything raised, a program that contradicts itself | Done | tests |
| Second working in another form; a third when they differ; only what two agree on is a finding | Done | tests. Both workings come from one model, so a shared misreading is still possible. |
| Figures worked out one at a time, each on the confirmed ones | Done | tests |
| Rates by slab worked out by the engine; a figure outside the rates, or resting on a later figure's rule, is questioned | Done | `by_slab`, `Mind._questions`; tests |
| Amounts on the way to a figure are recorded and listed when both workings agree on them | Done | `traced`, `on_the_way`; tests |
| A status that contradicts another list (in the leavers list, still active) is seen without a model | Done | `marks_that_do_not_fit`; tests in two unrelated areas |
| One more round for a test no program could carry out | Done | tests |
| Stop button ends an assignment or workpaper on the server (after the model call in progress) | Done | `stop_turns`; `tests/test_assignment_chat.py` |
| Reply and workbook written from what was really executed | Done | `genesis/deliver.py`; tests |
| Method notes as data; approved notes of the user, held to their own engagement | Partly done | `genesis/knowledge/` (24 general notes). No screen to add a note with dates in force. |
| Chat connection | Done | `_wants_assignment` / `_run_assignment`; `tests/test_assignment_chat.py`; prompt lab 485/487. `GENESIS_MIND=0` switches it off. |
| Separate tool registry | Not started | Not needed until the system can add tools itself |
| Memory layers (user, engagement, platform) applied to plans | Partly done | Approved lessons are passed as standing instructions. No separate layers or screen. |
| Reviewed creation of new tools | Not started | — |
| Word and PDF output of an assignment | Not started | — |

### Measured on assignments (28 Dec 2026)

| Set | What it is | Assignment layer | Earlier workpaper maker |
|---|---|---|---|
| Practice, 6 kinds | Kinds the layer was developed on, with data it had not seen (seed 3) | 26/26 points, 6/6 fully right, 0 clean items wrongly raised | 1/26, 0/6 (seed 1) |
| Practice, repeat | payroll, royalty, access with other data (seed 4) | 13/13, 3/3 | not run |
| Practice, after the last corrections | grant, travel, access, exchange difference with other data (seed 5) | 18/18, 4/4, after one correction: travel was first 7/8, marked "verified", because both workings added up the whole hotel bill instead of the part over the limit | not run |
| **Hold-out, 10 kinds** | **Written by an independent agent, not opened before the run, run once** | **17/91 points, 0/10 fully right, 13 clean items wrongly raised** | not run |

**Reading.** The practice result does not carry over. On unfamiliar work with ten or more connected rules the layer is not yet usable without a full human check. It is not "done".

Per hold-out case: gift cards 5/8, referral bonus 6/10, tender award 3/8, pharmacy expiry 1/12, unit allotment 1/7, container detention 1/11, and 0 for scrap weighbridge (of 8), meal programme (9), hotel rooms (9) and grant utilisation (9).

Two cases were marked "verified" although almost everything was missed. Causes found and corrected afterwards, each in a general way with a test:

| Cause | Correction |
|---|---|
| Tonnes held against kilograms by both workings | Units in the headings are compared; a program that mixes them is sent back |
| "How much …" in the request, but no figure planned | Asked again for the amount alone; if still not named, it is reported as open and the work is not "verified" |
| Only lists were compared, no rule tested, yet "verified" | Said in the reply, and the status is "requires review" |
| Weekday and clock numbers rejected as invented | Accepted where a date or time is judged |

The hold-out set is now used up for blind measuring, because its results have been read. The next measurement needs a new set.

Known weak points that remain: two workings by one model can share a misreading, so "confirmed by a second working" is strong evidence and not proof; a chain of dependent rules is planned as separate yes/no tests instead of one calculation per record; a rule that only defines something is tested as if it could be broken; three tables that must be worked through together; long assignments can hit the 15-minute limit in Low Power Mode.

## Answers about standards are backed by content (31 Dec 2026)

| What | Where |
|---|---|
| `sourced()` also tells whether content stands behind the answer: at least one statement with its number in brackets that fits the text of the note. The title of a standard is no proof, nor is a clause that is only named. An answer that cites, but has only titles behind it, is COMPLETED_WITH_WARNINGS with the code `title_only_source` | `genesis/knowledge/__init__.py`, `agent/engagement_assistant.py` |
| A statement with a number must share two telling words with the note. If not, the number is taken out there and the note is listed under "Cited but not supported". An item of one word is read with the line above its list | the same |
| Every run of numbers is read, however it is written ("[1, 7]", "[1][7]", "[1-3]", "[sources 9]", "(source 1)"), and only the numbers of real sources stay. Code and amounts such as [2,500] are left alone | the same |
| CARO 2020, clauses 3(i) to 3(xxi), with all sub-clauses, percentages, amounts and time limits, in our own words from the Order of 25 Feb 2020 (Ministry of Corporate Affairs). The copy read is the one before printing in the Gazette, where the number is still blank: S.O. 849(E) is as the user gave it | new `genesis/knowledge/caro_2020.json` |

Tests: `tests/test_audit_knowledge.py`. Two older expectations were changed openly: an answer that cites only the title of SA 570 is no longer plainly COMPLETED, and the made-up answer about the firm's own note now speaks of that note, because an unrelated one loses its number.
Asked of the real model in new wordings: CARO 3(vii), (iii), (xi), (xx) and title deeds were answered from the clause and COMPLETED; SA 505 came back with `title_only_source`.

Known limits: two words in common show that a statement is about the subject of the note, not that it is right. "What must the auditor say about a default on a bank loan under CARO?" is taken for a loan review, so it gets no sources (it says Partial). "caro ke clause 3(ii) me ... kya report karna hai" was answered with a list of the program's own tools; it now carries a warning, but the answer is of no use.

## TDS: directors, interest, sources (31 Dec 2026)

| What | Where |
|---|---|
| A commission, sitting fee or other fee of a director is under section 194J(1)(ba) at 10% from the first rupee, whatever section the file names (then "Section to check" says so). The salary of a whole-time director is under section 192: the tax follows from the income of the year, so it is named and not worked out, and no shortfall under another section is shown. "Remuneration" without a post, a commission to a whole-time director, or one figure of TDS for salary and fee together is "to confirm", never a demand. Read from the words, a column for the post, the name, the title, a register with a column for each payment, or the account and narration of a voucher | `workpapers/tds.py`, words in `workpapers/tds_rates.json` |
| Section 194A at 10%: Rs 50,000 from a bank, co-operative bank or post office (senior citizen Rs 1,00,000), others Rs 10,000; for 2024-25 Rs 40,000, Rs 50,000 and Rs 5,000. No tax on interest paid to a bank, insurer or the Government; Form 15G/15H is "to be seen"; an age or a payee the file does not say is "to confirm". Lists of loans or deposits taken are read by their interest column. Interest received, on securities, to partners or on late taxes is left alone | the same |
| Every rate of every year names the section and its primary source (the Act, a Finance Act or a notification) with the official address. Blogs are gone. 2026-27 says that the Income-tax Act 2025 applies from 1 April 2026; what was read in the Bill only is "to check" and stands on the workpaper and in the reply as a limitation. A rate without a primary source makes the reply Partial | `tds_rates.json`; `Procedure.limits`, shown by `pack.py`, `wp.py`, `checks.py` |
| A note (firm's or shipped) that names no Act, standard, rule or notification cannot make an answer Completed: code `no_primary_source`, and the reply says so. A web address counts only when it is an official one | `Note.primary`, `behind()` in `genesis/knowledge/__init__.py`; `agent/engagement_assistant.py` |
| Every shortfall, on its line, in the finding and in the total, names section 40(a)(ia) (30%), section 201(1A), Form 3CD clauses 21(b) and 34 and CARO 3(vii)(a); for 2026-27 the sections of the new Act with the old ones | `tds_rates.json` (`if_short`) |
| A piece of work a check did only in part (some payments of a year without rates) is Partial, also when the rest of it was done | `_declare` in `agent/engagement_assistant.py` |
| "Check the TDS on these payments" was judged by the model (3 minutes, a commission to a director under 194H called right, Partial). It now goes to this check: 0.1 seconds, no model | `workpapers/asked.py`, `workpapers/checks.py` |
| The texts of the sealed requests left the repository. `benchmark/SEALED.md` keeps number, file and SHA-256; `benchmark/sealed.py` asks nothing when a text is missing, added or changed | `benchmark/sealed_requests.local.md` (ignored by git, on this Mac only) |

Tests: `tests/test_tds_directors_and_interest.py` (new), `tests/test_tds.py`, `tests/test_audit_knowledge.py`, `tests/test_sealed_requests.py`. Changed openly: section 194A is no longer "not tested"; the source of the rates is an official one and not a chart; "TDS on salaries" is now a known piece of work and still missing when only PF was done; a firm's note about its own limit is "done with warnings", because it names no law.
Planner patterns: 362, alternatives 1,413, listed words 1,305, as before. The words for directors and interest stand in `tds_rates.json`, and one topic and ten words were added to `asked.py`; that count does not cover them.

GitHub: run of `58d0c96` red (no Mac came, Linux stood in: 921 passed, 1 failed, 109 blocked; the one was a test of our own that needs the Mac sandbox and did not say so, now marked). Run of `127eef1` green on a Mac: 1,033 passed, 0 failed, 7 blocked.

Known limits: the official pages did not open to a program, so rates were compared with extracts of them; clause numbers of the Finance Acts are not named because the sources disagreed. Whether a depositor of a bank is a senior citizen is asked when the file does not say it. The first public commits still hold the texts of the sealed requests; taking them out means rewriting the history. Kept as measured: the sealed score was not measured again for this change.

## Latest check results (28 Dec 2026)

| Check | Result |
|---|---|
| All test files | 638 passed, 0 failed, 12 skipped, 38 files. `test_reconciliation_golden.py` cannot run: `tests/fixtures/golden/reconciliation.json` is neither in the project nor in its history. |
| Daily checks (`ci/`, see [DAILY_CHECKS.md](DAILY_CHECKS.md)) | 546 tests: 539 passed, 0 failed, 7 blocked (missing recorded values 4, LibreOffice 2, not applicable 1). Lint: 467 findings, 4 of them real errors not yet fixed (`sheet_loc` undefined in `tools/document_intelligence.py`, two lines in `workpapers/procedures.py` that need Python 3.12 while `pyproject.toml` promises 3.9, `Any` in a test). Types: 610 known errors. Dependencies: Pillow CVE-2026-137940, no fix published yet. On GitHub, first full run 28 Dec 2026 ([report issue](https://github.com/Ritesh123423/GenesisAI/issues/1)): 540 passed, 0 failed, 6 blocked; lint Failed on the same 4; practice, live server and AI review Blocked. |
| Capability benchmark, 10 made-up client files ([report](../benchmark/REPORT.md)) | 10 of 10 questions fully answered, 55 of 55 points (before the fixes: 0 of 10, 8 of 55). The same 55 points are found when each file is sent with only "please check everything here", without a call to the model |
| New agent team tests | 13/13 |
| Template roll-forward tests | 12/12, plus 2/2 through the chat |
| Prompt lab | 485/487 (same 2 Word/PDF misses as before) |
| Data lab | 176/176 files, 0 new raised, 240/240 routed |
| New-areas lab | 50/51 |
| Real FS file | Full team run in about 22 s, no model needed |

## Next priorities

1. Unfamiliar multi-rule assignments: one worked-out record per row (every definition, limit and cap in order), then compare with what was charged or paid. Then a new blind set.
2. Tax-law knowledge checks.
3. Template format on a real pair of last year's working and this year's client data (none in the workspace yet).
4. Word and PDF from the team.
5. Workpaper preferences learned and applied.
6. Benchmark the installed models.

## Known limits: template format

- Two-row headings are read when the upper row is a row of group headings. Deeper headings are not tested.
- Formulas using functions outside the evaluator's set (for example VLOOKUP, INDEX, OFFSET) are kept. The reviewer cannot re-compute them, so they are listed as open; Excel recalculates them on opening.
- New rows are added to a listing only when at least half of last year's items, and at least two, match this year's data. Otherwise nothing is added and the reason is noted.
- Merged-cell layouts are re-merged after an insertion. Charts and pivot tables are not adjusted.

## Master brief 2

The planner pattern count (`ci/planner_patterns.py`: calls of `re`, alternatives inside the patterns, words in lists, in `planner.py` and `rules.py`) may only go down; a test holds it at 362 / 1,413 / 1,305.

| Phase | Capability | Status | Evidence |
|---|---|---|---|
| 1a | A formula total counts only when it stands in the files, takes in every line since the last total once, or does to the totals beside it what each line does to its own figures. A formula that cannot be worked out is reported | Done | `genesis/checker.py`; `tests/test_honest_checker.py`; 298 workbooks made earlier give no false alarm |
| 1b | A cash credit, overdraft, loan or negative balance never stands under cash and cash equivalents without the user's word: it goes under borrowings and the user is asked (Ind AS 7); "yes" moves it. Every finished workbook is looked at, whatever made it | Done | `genesis/cash_class.py`; tests; asked live with the real 7B model on a made-up `.xlsb` |
| 1c | A fault found by the checker, or a part that is missing, makes any reply Partial, also a greeting or a help turn | Done | `agent/completion.py`; tests |
| 2 | 25 sealed requests in English, Hindi and Hinglish on four new made-up files, the right figures worked out from the lists alone, a judge (fully right, partly right, wrong, false Completed), and a test that fails when a request or seven words in a row of one stand in `audit_agent/` | Done | `benchmark/SEALED.md`, `benchmark/sealed.py`, `benchmark/sealed_files.py`; `tests/test_sealed_requests.py`; scores below |
| 3a | A question to the model without tools goes through `Gateway.ask`. Only a question that holds no rows of a file, in a conversation without files, may go to a provider the user switched on (since phase 2 of the work order: and outside any engagement), with names and identity numbers covered; the reply says who answered. Every model call, also one with tools, leaves a line in `model_usage.jsonl`, never what was said | Done | `agent/ollama_client.py`, `genesis/gateway.py`; `tests/test_one_brain_path.py` |
| 3b | A program the model wrote runs in a process group of its own. At the time limit, above 4 GB of memory and at its end the whole group is stopped, also a child that left it, and the reason is told | Done | `genesis/sandbox.py`; `tests/test_sandbox_limits.py` (a real forked child, a real 5 GB allocation) |
| 4a | The standards catalogue has an "audit" section: 28 Standards on Auditing, CARO 2020 paragraph 3 clauses (i) to (xxi), Schedule III Divisions I to III and nine sections of the Companies Act 2013. Numbers and titles only. The standards agent looks in both sections, for an audit in India only | Done. In June 2026 revised Standards on Auditing were reported to be on their way; I found no notification, so the catalogue says to check which version applies | `genesis/standards_catalogue.json`, `genesis/agents.py`; `tests/test_audit_knowledge.py` |
| 4b | The knowledge store leaves small words out (English and Hinglish) and orders by bm25. Playbooks and approved records are scored on one scale from 0 to 1 and merged | Done | `agent/knowledge.py`, `agent/rag.py`; tests |
| 4c | A question without a file gets the best passages (standards, methods, the firm's approved notes), and the reply lists the ones it cites. When it cites none, the reply says so and names what the library holds, or says that no source was found; such a reply is "done with warnings", not Completed. The firm's own notes keep a question on this computer | Done. The catalogue holds titles only, so what the model says about a standard's content is still its general knowledge, and the reply says that | `genesis/knowledge`, `agent/engagement_assistant.py`; tests; two live questions on the 7B model cited SA 570 and CARO clause (vii) |
| 5 | TDS check in the full review (`workpapers/tds.py`): payments under 194A, 194C, 194H, 194I, 194J and 194Q and to directors, party by party and year by year, from a list with a TDS column or a ledger with vouchers and a TDS account; short and missing deduction with rate, limit and the rows it rests on. Without the model | Done. What the file leaves open is never decided: an unknown payee is held to the lower of two rates, a certificate without its rate and a transporter without a declaration are "to confirm", 194Q is said with its condition (buyer's turnover above Rs 10 crore). Limits are held against the payments in the file only. "Check TDS" as a request of its own still goes to the model; the check runs in the full review and with "you missed the TDS check" | `tests/test_tds.py` (32 tests: at, below and above each limit, 1% and 2%, certificates, no PAN, months, vouchers, two Acts) |
| 5 | Rates, limits, words and sources in one file, `workpapers/tds_rates.json`, for 2024-25, 2025-26 and 2026-27; a test fails when a rate, limit or section stands in the code. Since 31 Dec 2026 every rate names its primary source and what is open stands on the workpaper as a limitation, see "TDS: directors, interest, sources" below | Done, with that open point | `TheLaw` in `tests/test_tds.py` |
| 5 | No column or account for TDS, no section and no words that say what a payment was for, or a year without rates: the reason goes to "Not done and why". It leaves the review unfinished only when tax is due by the limits | Done | `InAFullReview` in `tests/test_tds.py` |
| 6a | The name of the firm is a setting of the computer: `firm.json` in the project folder, left out by git (`firm.example.json` shows its form), read by `audit_agent/firm.py`. Without it the papers carry "Audit firm". Taken out of `genesis/paper.py`, `workpapers/maker.py`, `workpapers/wp.py` and also `workpapers/house_format.md`, one comment and one test | Done. **Still there:** commits made before this one hold the name and are public; removing it from them means rewriting the history, which needs the owner's decision | `tests/test_firm.py` (one test fails when a firm's name stands in the program) |
| 6b | GitHub tests: a Mac when one is free within 6 minutes, else Linux as well; tests that need the macOS sandbox run on a Mac only and are Blocked on Linux. The run of `fc99f59` had failed for this reason: no Mac came free in 15 minutes and no test ran | Done | `tests/test_daily_checks.py`; the Linux way was started by hand on GitHub (`tests_on: linux`): at first 33 tests failed there, 31 of them because they need a Mac and did not say so, 2 in made-up scans drawn with another font (one of them a real fault: a colon read as a 1 lost the date of the invoice, corrected in `d4b839e`). The run of `d4b839e` on Linux: 900 passed, 0 failed, 98 blocked |
| 7a | A request above 45 MB, or above 64 KB before sign-in, is refused with 413 and never read into memory; one that does not say its length is refused with 411. **Changed with it:** the largest file is now 33 MB (was 40), because a file travels as text a third longer than itself | Done | `tests/test_request_security.py` |
| 7b | After 5 failed sign-ins for one e-mail address from one computer the next one waits 15 seconds, doubling up to 15 minutes; 20 for one address from anywhere or for one computer with any address. The answer says how long (429, `Retry-After`). An unknown address costs the same work and gets the same answer. Kept in memory: a restart of the program forgets it | Done | the same file |
| 7c | The session is only in an HttpOnly, SameSite=Strict cookie: not in the login answer, not in the page's storage, and no longer accepted in a header. The cookie carries the port in its name, so two copies on one Mac do not sign each other out. Because the browser sends a cookie along by itself, a change asked for by a page of another address is refused. Content-Security-Policy: only the page's own scripts, known by fingerprint, and connections to this server only; styles in the page stay allowed | Done | the same file; in a real browser: sign-in, upload, all 28 screens, sign-out, nothing blocked by the policy |
| 7d | `/api/workspace`: only the folder the program was started with, what is below it, and folders in `GENESIS_WORKSPACE_ROOTS`; links that lead out are followed first, so they are refused | Done | the same file |

Sealed requests (`benchmark/sealed.py`, 25 requests, real model, each measured on an exact copy of the commit). No code was changed because of a result.

| Commit | Phase | Fully right | Partly right | Wrong | False Completed |
|---|---|---|---|---|---|
| `433a138` | 2, first try | 13 | 4 | 8 | 6 (requests 5, 8, 10, 15, 16, 24) |
| `fc99f59` | 3 | 13 | 4 | 8 | 6 (the same ones) |
| `ad90563` | 4 | 13 | 4 | 8 | 6 (the same ones) |
| `a10ed30` | 5 | 13 | 4 | 8 | 6 (the same ones) |
| `e4bf8b0` | 6 | 13 | 4 | 8 | 6 (the same ones) |
| `bf61b1e` | 7, final | 13 | 4 | 8 | 6 (the same ones) |
| `35e6402` | false Completed first (31 Dec) | 17 | 2 | 6 | 2 (requests 16, 20) |
| `2bdc361` | removals and splits (31 Dec, 1 Jan) | 16 | 1 | 8 | 3 (requests 12, 16, 20) |
| `2bdc361` | second set, 26 to 50, first try | 15 | 7 | 3 | 2 (requests 27, 45) |

Of the six false ones on the first try, three (5, 8, 24) left out a condition on the date and listed every row, one (15) looked for an empty cell where the file says No and found nothing, one (16) builds on 15, and one (10) filled the column of increases with zeros. None of the replies noticed.

## False Completed first (31 Dec 2026)

Commits `8e95c6c` (app) and `35e6402` (GitHub check). The four causes, fixed for any request and any file, without the model:

| Cause | What the program does now | Where |
|---|---|---|
| A condition on the date was left out and the reply said Completed | Before, after, between, since, till, dated, a month, a quarter and a financial year are read from the message in English, Hindi and Hinglish, with typing mistakes. The condition is put into the choice of rows, on the date column the words name ("came back before" is the return date). The finished rows are held against the days once more. When no column fits, or the days only could be the time a figure is worked out for, the reply is Partial and names the condition | new `genesis/when.py`; `genesis/planner.py`, `genesis/checker.py` |
| "No", "Nil" or "-" was taken for an empty cell | They stay what they are, also between dates and figures, and a copied column shows them. "Not checked" takes every row that says no or says nothing, and the reply says how many rows were empty or said it in another way. "Blank" in the user's own words means empty only. "-" between figures is nil until the user says "treat - as blank" | new `genesis/blanks.py`; `genesis/evidence.py`, `data/values.py` |
| A column was filled with zeros | A figure nobody could work out is left blank, marked "Not worked out", named in the reply, and the reply is Partial. The same for a row that lacks what the rule needs, and for a rule whose inputs no file has | `genesis/blanks.py`, `genesis/tracing.py` |
| The checker let these pass | `checker.refused` holds every table against all three. Engines that look at whole files (ready-made checks, the data engine, the agent team) are held against the days as well | `genesis/checker.py`, `agent/planned_work.py`, `agent/engagement_assistant.py` |

New tests on made-up files of a factory gate and a hospital: `tests/test_conditions.py` (27). One expectation of an older test was changed openly: interest on a bill without a due date is now blank, not 0 (`tests/test_code_runner.py`).
Planner patterns: 362, alternatives 1,413, listed words 1,305, all as before. The words for days and for "no" stand in the two new files, which that count does not cover.

GitHub: the tests on a Mac are a workflow of their own (`mac-tests.yml`) that the daily run starts and waits for. `continue-on-error` was tried first and is not enough: a cancelled job left the trial run "cancelled", not green.

Found on the way, not fixed: "interest on overdue bills" also lists bills that are fully received (10 of 28 in a made-up file) and says Completed; an ageing by days asked for with "outstanding" adds up other columns than the balance (it says Partial).

Sealed requests, measured once on `35e6402`: 13 to 17 fully right, 4 to 2 partly right, 8 to 6 wrong, false Completed 6 to 2. Requests 5, 8, 15 and 24 are now fully right; 10 is still wrong and says so (Partial).
Two are false: 16, as before, and 20, which is new: it was wrong and Partial, and is now half right (one of two counts) and says Completed. Request 18 went from partly right to wrong, Partial both times. The answers were not read and nothing was changed because of the result, so the causes were read afterwards, for Task 3, and nothing was changed for them:
- 16, a follow-up that asks to take some bills out of the list: the rows to be taken out were kept and the others dropped. General cause: "remove those that ..." is read as a choice of rows, and the checker tests that a condition was applied, not in which direction.
- 20, a figure and a count for each of two groups: the table was made from rows already limited to one group, so the other group got its figure and a count of 0. General cause: a split into both sides is built after a choice of one side, and rows that nobody asked to leave out are noted but do not stop Completed.
GitHub run 52924258596 is green with the new hand-over (a Mac was free, 'Tests on Linux' skipped). What the run does when no Mac comes, when GitHub takes it away, when it breaks down and when the workflow cannot start is tested with a stand-in for `gh` (`tests/test_daily_checks.py`), not yet seen on GitHub itself.

## Rows that are taken out, and splits that start from all rows (31 Dec 2026)

Commits `eb94144` (app) and `2bdc361` (second sealed set, hashes only). Git history was not rewritten. Written for the two causes behind the last two false Completed (16 and 20). **The sealed run shows that both are still false**, and that the removal reader made a new one; see the scores below.

| Cause | What the program does now | Where |
|---|---|---|
| "Remove those that ..." was read as a choice, so exactly the rows that should go were kept | Remove, exclude, drop, other than, except, without, "hata do", "ke alawa", "छोड़कर" and their like are read from the message, in the first request and in a follow-up. The program works out which rows they mean and turns the test round itself; the model is only asked which rows a description means, never the direction. Two conditions joined by "and" are read as both or as either from the way the sentence describes the rows, and the reply says how many rows were taken out and by which test. A later "put them back" undoes it | new `genesis/removal.py`; `genesis/planner.py`, `genesis/when.py`, `genesis/wording.py` |
| The checker tested that a condition was applied, not which way | Every row left in the finished table is held against what was to go. One that meets it, a row that is gone although it does not, or words nobody could read: not Completed. Ready-made checks, which look at whole files, say which rows they did not leave out | `removal.kept`, `removal.outside`; `checker.refused`; `agent/planned_work.py` |
| A split was built from rows already limited to one of its own groups | Such a condition is dropped and the reply says so; conditions on something else, on days and removals stay | new `genesis/groups.py` |
| A group with no rows passed | A group that comes out empty, is missing, or counts 0 beside an amount, although the file has rows for it: Partial, with the number of rows it should have | `groups.emptied`; `checker.refused` |
| Found with the real model: "if late then 1 else 0" in a table that adds up went to the model as a program, which once counted every row as in time | It is the count, or the sum, where the test holds, and the program works it out. So is a table with one row for each class | `groups.as_figures`; `genesis/rules.py` |
| Found with the tests: `count where ...` counted every row, "Mode = 'Cash' and Amount > 5" lost its second half, and a name with "and" in it was cut in two | Read as they stand | `genesis/rules.py`, `genesis/wording.py` |

New tests on two made-up files, a donations register and a courier's parcels: `tests/test_taken_out.py` (28).
Planner patterns: 356 (were 362), alternatives 1,410 (1,413), listed words 1,305 (the same); the limits in `ci/baseline.json` were lowered to these. That count covers `planner.py` and `rules.py` only. The words that take rows out are a language list of their own: about 1,000 in `removal.py`, in English, Hindi and Hinglish spellings.
All tests on `eb94144`: 1,092 passed, 0 failed, 12 skipped; with the second sealed set 1,093 passed, 0 failed, 13 skipped (Tesseract, LibreOffice and a fixture that are not on this Mac; one more in that run only, not found again). The three labs 51 of 51.

GitHub: runs of `96a7b8c`, `eb94144` and `2bdc361` green, each with the tests on a Mac.

Known limits: "cash wale nikal do" can mean "list them" or "take them out"; it takes rows out only with "ko", or with "list se", "isme se". Rows that stand twice are not reduced to one: "remove duplicates" says Partial.

Sealed requests, both sets asked once on an exact copy of `2bdc361`, first try, nothing changed because of the result:

| Set | Fully right | Partly right | Wrong | False Completed |
|---|---|---|---|---|
| Old, 1 to 25 | 16 (was 17) | 1 (2) | 8 (6) | 3: 12, 16, 20 (was 2: 16, 20) |
| New, 26 to 50 | 15 | 7 | 3 | 2: 27, 45 |

Causes, read after the scores and **not fixed**:

| Request | What went wrong |
|---|---|
| 12, new, made by this work (it was right before, and Partial) | A word for the total of a period was read as days, the removal then took out every row, and "nothing is left" passed as Completed |
| 16 | The Hindi verb that can mean "list them" or "take them out" stood with a pronoun the reader does not know, so it was no removal and nothing tested the direction. A verb with two meanings has to be asked about, not passed over |
| 20 | The rule of a column names a condition, but its amount takes in every row; the amount of the other group is a copy of it. A count is worked out again from its condition, an amount is not |
| 27 | A follow-up on a reply that was Partial says Completed: what was open before is forgotten. The removal itself was right |
| 45 | A ready-made check for bills paid twice goes by bill number. The message gave another test for it, and the reply did not say that it was not used |

The run took 27 hours and not one: the lid was closed at 16:05 on 31 Dec with the Mac on battery, where `caffeinate` does not keep it awake. 20 to 24 and 26 to 36 were asked while it slept and woke. None of those replies names a failure of the model, but an effect on them cannot be ruled out. 12, 16 and 45 were asked while it was awake.

## Files that stopped a chat (2 Jan 2027)

Commits: `5253ed6`, `d518769` and `81d6e09`.  
Tests: 1,282 passed, 12 skipped, 0 failed; the three labs unchanged (176 of 176, 485 of 487, 51 of 51)  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

Reported from the app: "use this" and "use only the final sheet …" ended with "The assistant could not complete this turn.", and the first message of the chat was answered with "Please provide the document for analysis." although a file was attached.

| Cause | What the program does now | Where |
|---|---|---|
| The workbook was saved as "Strict Open XML", a form of .xlsx the Excel library cannot open. A chat keeps its files, so every later message failed too | Excel, Word and PowerPoint files in this form are read like any other. The stored original is never changed | `tools/office_file.py` |
| One file that cannot be opened (damaged, password) stopped the whole turn | It is set aside and named with the reason and what to do; the other files are worked on and the reply is Partial. When no file opens, nothing is started and the reply says why | `agent/engagement_assistant.py` |
| An error in the program was not logged anywhere | The kind of error is told, the full cause stands in the window the app was started from | the same |
| The planner's own line was passed on unread | The local model reads what the line wants: a decision, or documents, and for each document which attached file holds it. Only when nothing it asks for is missing, every check that fits the files is made instead; the reply says so and is never plain Completed. Any other question is still asked. File names do not go to an outside provider for this | `agent/planned_work.py` |
| The model limited a list of accounts to "account number is not blank", which nobody asked for. Accounts with amounts but without a number were not in the paper, only its second sheet counted them, and the reply said Completed | Such a condition on the name or number the rows go by is taken out when a row it shuts out has an amount. The rows stay, and the reply says how many have no number. Who asks for only those with a number still gets only those | `genesis/blanks.py`, `genesis/planner.py` |
| Found with its tests: "Locker No != ''" was read as "is empty", the opposite | Read the right way round, also as `<>` | `genesis/rules.py` |
| A workbook with hundreds of sheets took minutes: it was opened again for every sheet, and the period was looked up again for every table | Opened once for its visible sheets, each period looked up once. The three files of the report (679 sheets): 34 seconds without the model, before more than 4 minutes | `genesis/evidence.py`, `workpapers/readers.py`, `workpapers/full_review.py` |

Trial with the real model on 36 made-up lines: 34 read right. The other two asked for a file although it was attached, which is the harmless side. A first wording of the question read 17 of 20 right, and its three misses were of the harmful kind (a document that was not attached was taken as attached), so it was replaced.

The messages of the report once more with the real model, on a local copy, counts only:

| Message | Before | Now |
|---|---|---|
| "please analyse the following document ..." | "Please provide the document" | Partial, a working paper of 9 sheets, 32 open points named |
| "use this" | stopped with an error | Asks what to make from the file |
| "use only the final sheet and make the workpaper ..." | stopped with an error | Completed. Only the sheet with "final" in its name is used; all 325 accounts are in the paper and both amount columns add up to the sheet's own totals |

Only rows, totals and sources were compared, not whether the layout is the one wanted. Sent alone in a new chat, before the last of the three commits, the third message gave a Partial with all 325 accounts and three open points named.

Also corrected: the two errors GitHub's type check counted above its limit since `e120d88` (603 against 601).

Limit: a file uploaded before this stays marked as failed in the Evidence Register until it is uploaded again; in a chat it is read.

## Work order, phase 7: last corrections and final scoring (2 Jan 2027)

Commits: `2824a57`, `107f997` (what GitHub found in phases 6 and 7, see below) and `2b4f601` (what the real model showed).  
Tests: 1,258 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 459 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed:

1. **Deposits go by the time left** (`genesis/cash_class.py`). The original maturity only decides whether a deposit is a cash equivalent (3 months or less, Ind AS 7 para 7). Any other one goes by the time from the balance sheet date to its maturity: 12 months or less is "Bank balances other than cash and cash equivalents", more is "Other financial assets (non-current)". A missing maturity date or balance sheet date is asked for in one question, and the answer completes the same workbook without the model. The program no longer assumes a balance sheet date for this.
2. **A figure on the other side is another statement** (`genesis/knowledge/__init__.py`). "Less than six months [1]" is not backed by CARO 3(vii), which says "more than six months". Read for every figure: more, less, at least, not exceeding, within, beyond, above, below, "or more", negations ("not deposited within"), and the same in Hinglish.
3. **Only notes that apply to the engagement.** `passages()` and `search()` take jurisdiction, framework and date, and leave out shipped, approved and catalogue notes that do not apply. An engagement has two new fields, Country and Reporting framework; blank means India, Ind AS and, without a reporting period, today. The form for a note has Country, Framework, In force from and In force until.
4. **Long notes are split by heading,** not cut at 1,200 characters. Each part is found and cited by its own heading ("Branch manual: Vehicle log books").
5. **"Which clause of CARO asks about fraud, and which form is filed?"** is answered from clause (xi): Form ADT-4, section 143(12). A question that names a law without a number is looked up by subject in the content of that law.

Found while testing and fixed: in a chat that held a file, "What must be reported under CARO 3(vii)?" was answered with rows of that file and marked Completed. A pure question on a law or standard is now answered from the library there too, unless a word of it heads a column or names a sheet, or a file about that very subject came with it. "Clause (xi) asks about fraud [1]" lost its source, because only one of its words stands in the text of the clause; its number and subject now count. "²" in a text stopped the reader of figures.

GitHub's run for phase 6 passed all tests (Linux: 1,101 passed, 153 blocked) but ended Failed: 604 type errors, 3 over the limit of 601, from one variable name used for two things. Phase 7 added 5 from one line. Types are checked only there. Both corrected in `107f997`; no behaviour changed.

Final scoring: both sealed sets asked once, on `e120d88`, with the real model. The Mac was on power with the lid open.

| Set | Fully right | Partly right | Wrong | False Completed |
|---|---|---|---|---|
| Old, 1 to 25 | 16 (was 16) | 1 (1) | 8 (8) | 2: 16, 20 (was 3: 12, 16, 20) |
| New, 26 to 50 | 17 (was 15) | 6 (7) | 2 (3) | 0 (was 2: 27, 45) |

"Was" is the run on `2bdc361`. Nothing was changed because of the result. No request failed for lack of the model. The app on port 8787 was used with the same local model during requests 3, 4, 12 and 15, and tests ran beside 19 to 35; that made them slower. 12, 27 and 45 are no longer false; 16 and 20 still are. The run took 63 minutes.

Trial with the real model, a bank statement attached: "Which clause of CARO asks about fraud, and which form is filed?" gave clause (xi) and Form ADT-4 with the source, Completed, in 10 seconds.

Changed expectations in existing tests, from point 1: the made-up bank list of `test_honest_checker.py` got a maturity date for its deposit, and the list without one is now a test of its own that must ask.

Limits:

- "FD 6 months" without a maturity date is asked about, as ordered, although it cannot have more than 12 months left.
- "At least" and "more than" count as the same side, and a statement that gives a figure without a side is accepted.
- In a chat with files, a Hinglish question on a law still goes to the plan for the files.
- Notes recorded before have no country or dates, so they apply everywhere until someone fills them in.

## Work order, phase 6: SA 230 workpaper revisions (2 Jan 2027)

Commit: `c4ce49b` (and `a5db416` for what GitHub found in phase 5, see below).  
Tests: 1,242 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 458 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed:

4. **By, When and Why on the workpaper.** The sheet "Revision log" has the columns By, When, What you said, Why and Evidence for every change made through the chat, an undo included. Where no reason was given it says so. A log written before is read as it stands and goes on in the new columns (`workpapers/pack.py`, `workpapers/revision.py`).
5. **Every version is kept and can be opened.** `artifacts.revise` keeps each version with who, when, request, reason, evidence and review state; the single copy kept until now is taken over as a version. A kept file that was altered on the disk is not handed out. Routes: `GET …/artifacts/<id>/versions` and `…/versions/<n>/download`. On the page each file card has "Versions", and an engagement has a tab "Generated files", so that a second person can find the file.
6. **A figure of the client is changed only with a reason and an evidence reference** (`workpapers/grounds.py`). Without them the old figure stays, the reply is Partial and asks for what is missing in one question; the answer completes the change. Evidence is a file of the engagement, a document with its number or date, or a file sent with the message. The file the wrong figure was taken from counts only if the new figure stands in it. Read by position in the sentence, no list of reasons. A blank cell, or a figure the user typed in themselves, needs none.
7. **A change takes the sign-off away.** The file goes to Pending review, and the name and date in the workbook's sign-off block are cleared, also after an undo. Whoever made or changed a file cannot sign it off (403), and a version that changed since it was opened is not signed. The same holds for the papers of the workpaper register, whose edits now keep the old words; an approval can no longer change a conclusion that is already there.

Found while testing and fixed: a file from any earlier message would have counted as evidence for a later correction; now only one sent with the message, or named. Undoing a correction asked for its evidence again.

GitHub's run for phase 5 had failed although all tests passed on this Mac: two tests from phases 1B and 3 need the Mac sandbox and were not marked so (Linux reported Failed instead of Blocked), and one reused variable name gave 35 type errors. Both fixed in general: the tests are marked, the variable has its own name.

Trial with the real model on a made-up payroll file: "Bharat ka PF galat hai, 1,620 hona chahiye" gave Partial with the question and the old figure; "register me ulta type ho gaya tha, challan CH-88 dekh lo" completed it in the same workbook.

Changed expectations in existing tests, all from the order: a correction of a figure without grounds is Partial first (`test_corrections.py`, `test_amend.py`), the log column "Date" is "When", and the auditor who prepared a paper gets 403 where the same person could approve it (`test_platform_api.py`, `test_platform_phase3.py`, `test_stage1_2_procedures.py`).

Limits:

- The program records which document is named; it does not open it to see whether it shows the new figure. The log says whether it is a file of the engagement or only named by the user.
- A change that is no figure (a colour, a name, a column) needs no reason; the log then says "No reason given".
- A single account cannot sign off its own papers. A reviewer who changes a file becomes one of its preparers, and a third person has to sign.
- A reviewer's name typed in the chat is only a name in the workbook. The sign-off that counts is the one under the reviewer's own account.

## Work order, phase 5: cash and bank classes (2 Jan 2027)

Commit: `a041a7f`.  
Tests: 1,211 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 460 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed, in `genesis/cash_class.py`:

1. **A loan, overdraft or cash credit is a borrowing only when the balance is below nil or the text names no asset.** An FD under lien for a term loan stays an asset. A loan or an advance the company has given is no borrowing and no cash: the cell is left blank and the head is asked. "Overdraft against FD" with a balance above nil can be either, so it is asked too.
2. **A deposit goes by its original maturity** (Ind AS 7 para 7, Schedule III), read from the day it was made and the day it falls due, from a tenure column, or from its name ("FD 15 months", "12M", "6 mahine"). 3 months or less: cash and cash equivalents. Over 3 and up to 12 months, earmarked balances and unpaid dividend accounts: bank balances other than cash and cash equivalents. Over 12 months: other financial assets (non-current). When the file does not say it, or its name and its dates disagree, the cell stays blank, the reply is Partial and asks. "6 months" or "1 Oct 2025 to 1 Apr 2026" answers it, and the reply is then Completed.
3. **A balance below nil with no OD or CC words is a book overdraft** under other financial liabilities, with one question for all such accounts. "Yes" moves a single one to Borrowings.

Found in a trial with the real model and fixed by the general cause: the plan took the class over as a copy of "Type of account", so no rule ran at all. A column the layout works out is a copy only when the column of the file is that column (`planner.py`, no pattern added). A plain current or savings account the model had called a borrowing is now settled by the program. In the last run all 8 accounts of the made-up file stood under the right head.

Also: an open point is closed when its question is answered (`completion.answered`); before, it was said again.

Changed expectations in existing tests: the head is now called "Bank balances other than cash and cash equivalents", and a current account below nil is a book overdraft where it was a borrowing. Both follow from the order.

Limits:

- A deposit made for over 12 months that falls due within 12 months of the period end is put under non-current, as ordered. Schedule III looks at the time that is left to split current from non-current.
- A deposit with only a maturity date is asked, unless it falls due more than 12 months after the period end.
- Escrow and other restricted accounts are known as earmarked only when the file says earmarked, lien, margin or unpaid dividend; otherwise the model's reading stands and is read twice.
- In the same trial the reply also listed the client's name ("Neela Textiles ke liye") as a wish nobody fulfilled. That is an older weakness of the wish check, not part of this phase, not changed.

## Work order, phase 4: knowledge citations (2 Jan 2027)

Commits: `6bb327d`, `7f4330f`.  
Tests: 1,196 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 460 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed:

1. **Every figure of a cited statement has to be in the note.** Besides two shared words, each number, amount, percentage, period and number of a section, clause or schedule is looked up in the text of the note. "six months", "6-month", "half a year" and "6 mahine" are one figure; "one year" is another. When one is missing, the source number is taken out, the reply names the figure ("Not in the note: “one year”") and ends COMPLETED_WITH_WARNINGS, also when another statement of the same answer is backed. `genesis/amounts.py` (`figures`, built on the number words it already had), `genesis/knowledge/__init__.py` (`_not_given`, `_says_so`, `_weighed`, `refused`), `engagement_assistant.py`
2. **Primary only by its source.** `Note.primary` reads the source field alone: a standard or provision of `standards_catalogue.json`, or a provision on an official site. The text of a note no longer counts. The CARO notes now name their clause in the source, so they stay primary by the same rule.
3. **Nobody approves a note of their own.** The register keeps `created_by`, taken from the signed-in account and never from what the page sends. Approving one's own note gives 403. Older registers get the column when they are opened. `agent/knowledge.py`, `web/server.py`

Added, because the third point could be walked around without it: a note changed after its approval goes back to pending, and the one who changed its words (`edited_by`) cannot approve it either.

Changed expectations in existing tests: "section 194A(3) of the Income-tax Act" and "CBDT notification No. 61/2019" without an official address are no longer primary, and "more than Rs. 5 crore" is no longer backed by the note on clause (vii), which names no amount. Both follow from the order.

Tried with the real model on 7 questions about CARO. In the first round one true answer was refused, because "paragraph 3" in the name of the clause was taken for a figure; that is the second commit. Asked again it was backed, and so were 3 new ones.

Limits:

- The figure is checked, not its direction: "less than six months" still passes where the note says "more than".
- A count the model makes itself ("two things must be reported") is a figure too and is refused when the note does not give it. Only the line above a list is spared.
- Notes written before this change have no known author, so for them self-approval cannot be refused. The register on this Mac is empty.
- With two accounts, a note one wrote and the other changed has to be changed once more by its author before the other can approve it.
- "Which clause of CARO asks about fraud, and which form is filed?" is answered with a request for a file. Found in the trial, not part of this phase, not changed.

## Work order, phase 3: Indian documents (2 Jan 2027)

Commit: `e7fcc35`.  
Tests: 1,191 passed, 0 failed, 12 skipped (one of them, a real answer from the local model, was refused for lack of memory in the joint run and passed when run again by itself); labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 459 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed:

1. **Amounts and dates.** "Rs. 12,34,567.00", "INR 1,25,00,000.50" and "1,25,00,000" come out whole, as does western grouping. Before, "12,34,567.00" became "34,567.00" and "33800.00" became "800.00". A date is taken out of the text before amounts are looked for, so 31.03.2026 and 31.03 are never amounts. Dates are read as dd.mm.yyyy, dd-mm-yyyy, dd/mm/yyyy and dd-Mon-yyyy. The lines of a statement (`parse_unstructured_text`) use the same rules. `pdf_reader.py`, `parser.py`
2. **OCR page by page.** Only pages without text or with under 40 characters go through OCR, and what it reads is merged into its page. `ocr_pages` and `pages_not_read` are recorded. An empty page is not reported. `pdf_reader.py`
3. **A cut document is never completed.** Text over 100,000 characters sets `text_truncated` and a warning in the preview and in the run, whose status is then PARTIAL. `services.py`, `procedures.py`

Found on the way and put right, because the third point would not have held without it:

- The chat counted a document with unread pages as read in full. Answers, planned working papers, the assignment layer and the bank reconciliation now name the part that was not read and end as Partial.
- The page showed every run that was not COMPLETED as an error. It now shows a partial run with its warning, without the button for a workpaper.
- "Invoice references" and "Amounts found" on the page always said 0, because they were read from fields that do not exist.

Limits:

- A bare figure like "12.10", without a currency, can be a day and a month and is not reported as an amount. "31.03.26" is neither date nor amount.
- The chat reads up to 200,000 characters of a text file and says so beyond that; the 100,000 are the limit of the preview and of the extraction run.
- OCR was tried on made-up pages only.

## Work order, phase 2: privacy (2 Jan 2027)

Commit: `6aa2041`.  
Tests: 1,177 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 459 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305 and readers 69 / 512 / 3,063, both the same.

What changed:

1. **Whatever is said in an engagement stays here.** With an engagement set, or any file in the folder the conversation is about, a chat question goes to the local model only, also when the caller calls it harmless. How the text looks (`holds_rows`) no longer decides that; it is still the second lock in `outgoing`. `ollama_client.py`, `engagement_assistant.py`, `loop.py`
2. **No name leaves.** `mask_names` replaces every name by "name N": whole words, any case and spacing, "&" like "and", and one word of a name ("Rakesh") as well. The names come from all files of the engagement and from the client's own name. A column holds names when its heading says so (the headings the program knew, with director and entity) or when most of its words are written like names. Companies are found in small letters too ("pvt ltd"). If a file cannot be read for names, nothing is sent. `gateway.py`, `names.py` (new)
3. **No model checks its own plan** while another one may be asked: `Call.avoid_model`. The log line of the check names the model, whose work it checked and whether that was its own; the plan keeps `checked_by`. `gateway.py`, `checker.py`, `planner.py`

Changed expectation: a test wanted a plain question inside an engagement to go out to a provider that is switched on. By the rule above it now stays here, and the test says so. What can still go out: the planning and checking calls of an engagement approved for it, with names covered, and a chat question outside any engagement and without files.

Limits:

- With one local model and no approved provider, which is the case today, the model still checks its own plan. The log says "own_work". A second local model is used when it is installed and has 7B to 9B; the two are never loaded at the same time.
- A name that stands in no file of the engagement and is no company (a person only the message names) cannot be recognised in a planning call of an approved engagement.
- One word of a name inside a column heading ("Rakesh share") is left; a heading that is a whole name is replaced.
- `names.py` has two patterns of its own. They are about columns, not about how a request is worded, and are not in the pattern count.
- Tried with stand-ins only; no real provider was ever called.

## Work order, phase 1B: an independent check on the removal reader (2 Jan 2027)

Commit: `c61cf7c`.  
Tests: 1,156 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 459 (limit 463).  
Pattern count: planner 356 / 1,410 / 1,305, the same. Readers 69 / 512 / 3,063 (was 3,073), with the nine words of the tripwire counted in it.

What changed:

1. **No certainty, no removal.** When the answer comes without the model's chances, or with fewer or more of them than it has descriptions, "no" becomes a question and every description counts as unsure. `intent.py`
2. **A reading belongs to its engagement and its whole message.** It is kept by engagement, text and kind of message; a part of a message, or a longer text around it, finds nothing. `intent.py`
3. **Tripwire.** Nine words (remove, exclude, except, drop, hata, chhod, nikal, मत, बिना) are looked up without the model. One of them next to rows the model read as wanted gives one question before the work, and Partial when it was not answered. It never takes a row out. It is asked for the plan (`removal.unsure`), and once more from the message when the finished table is checked (`removal.kept`). It stays silent when the word belongs to something else: the borders, a tax, a column, "ki list nikal do". `removal.py`

The room for the nine words came from 22 words that stood twice in two lists of `asked.py` which are only ever used together; the combined list is the same as before.

Consequence: a request like "sirf cash wale nikalo" is now asked about once, although the model is sure of it, because "nikal" can mean both.

## Work order, phase 1: the five causes of a false Completed (2 Jan 2027)

Commit: `aeeb5be`.  
Tests: 1,133 passed, 0 failed, 12 skipped; labs 176 of 176 files, 240 of 240 and 485 of 487 requests (the same two as before), 51 of 51 planted errors; lint 459 (limit 463). The type checker is no longer whole on this Mac, so types are checked on GitHub only.  
Pattern count: planner 356 / 1,410 / 1,305, the same. Readers (`asked.py`, `when.py`, `blanks.py`, `removal.py`), counted for the first time: 70 / 516 / 3,361 on `7df9a56`, now 69 / 512 / 2,657; with the examples of the new `intent.py`, which are text for the model and no list, 69 / 512 / 3,073. The daily check fails when either group rises.

What changed, by cause:

1. **Totals are amounts.** "Quarter total", "sum of Q2" and "Q1 total" give no days. A quarter needs its year, or a word for a day in front of it ("before Q2"). `when.py`
2. **Removals are read from the whole sentence by the local model**, in English, Hindi and a mix, in any spelling; the lists of removal verbs are gone. It says of every description of rows whether they stand in the finished list, and how sure it is. Where it wavers, the clause is read once more alone. About 1.5 seconds a message. `intent.py`, `removal.py`
3. **Every amount is added up again under its own condition** from the client's rows before Completed, whoever wrote the program. A figure called "Eligible ITC" gets the condition "Eligible = Yes" when the plan forgot it. `recount.py`, `checker.py`
4. **Open points are kept with the conversation** and carried into every later reply about that workbook until they are done, answered or let go. Other work names them and keeps its own status. `completion.py`
5. **"Paid twice" is the same party and the same amount.** The bill number decides only when the message names it. `planner.py`, `audits.py`
6. **An empty table is a question.** When the file has rows and the table has none, the reply is Partial and asks; a form to be filled in may be empty. `checker.py`
7. **One question for a verb with two meanings** ("cash wale nikal do") or a pronoun without a name ("unhe hata do"), for a new request and for a follow-up. The answer holds for that conversation only.

Also found and put right: "forget it" was corrected to "forgot it" and never understood as an answer.

Changed expectations, because of point 6: `test_a_table_answers_when_the_ready_made_check_does_not_fit` wanted Completed for an empty list; it now wants Partial and the question. No other expectation was changed.

8. Found in a trial with the model: "ab dinghy bhi dikha do" added nothing and said Completed. Rows a message wants to see, that the file has and no table holds, now refuse Completed. The small model still changes the condition the wrong way there; the reply is Partial and names the rows.

Known limits: a ready-made check that tested all entries and found no exception still says Completed, because its table of what was tested is not empty. Without the local model nobody can read a removal, and the reply says so. The sealed sets were not asked again. What the model answers in the tests is a recording of its real answers (`tests/readings.json`); after a change of the prompt it has to be made anew with `GENESIS_RECORD=1`.
