# GenesisAI capability benchmark, 28 December 2026

Ten made-up client files, one realistic audit question each, asked the way the chat page asks them. The application code was not changed
(commit `ad04147`). Model: `qwen2.5-coder:7b`, on this Mac.

**Result: 0 of 10 questions answered fully, 4 partly, 6 not at all. Of 55 things a right answer needed, 8 were there.**
Reading the files is not the main problem: 6 of the 10 cases were read fully, 2 partly and 2 not at all. The bigger problems are what happens to the
question after that, and answers that look finished when they are not: **7 of the 10 replies were marked "Completed", and none of those was fully right.**

## Results

"Points" is my count after reading each answer against the answer key. Time is the first pass, then the second.

| # | File and question | File read | Answer correct | Points | Figures traceable | Useful workpaper | Time (s) | Errors and wrong statements |
|---|---|---|---|---|---|---|---|---|
| 1 | Trial balance (Excel): does it tally, which accounts look wrong? | Yes | **Partly**: difference of 27,000 right, suspense account named; two balances on the wrong side missed | 2 / 4 | Partly | Partly | 80, 81 | "Balance by Group" table adds up the **ledger codes**, not the balances: all 10 groups wrong |
| 2 | Balance sheet and P&L (PDF): check totals, current ratio, net margin | Yes | **No**: no ratio, no total checked | 0 / 5 | Quotes only | No | 21, 22 | Model said the net margin was 38.03% (it is 2.74%). The app marked it "Needs review", which was right |
| 3 | Scanned invoice (image): supplier, number, date, total, is the GST right? | Yes, every amount; one letter of a GSTIN misread | **Partly**: invoice number only | 1 / 5 | Yes | No | 4, 4 | Marked Completed with four of five parts unanswered |
| 4 | Bank statement (CSV) with the ledger: reconcile | **No** | **No** | 0 / 8 | No | No | 22, 17 | Said the attached file "is not found" |
| 5 | General ledger, messy headers: bills paid twice, cash above Rs 10,000 | Partly: page totals taken as entries | **No** | 0 / 6 | Partly | No | 104, 113 | Two false findings: said the grand total is wrong. It is right |
| 6 | Fixed asset register: depreciation against Schedule II | Yes | **No** | 0 / 4 | No | No | 86, 104 | Said "nothing to follow up". Four of 16 assets are wrong |
| 7 | Payroll: PF, ESI, net pay against the rules sheet | Partly: the rules sheet was not read | **Partly**: one of five wrong employees found | 1 / 5 | Yes | Partly | 47, 64 | One false finding: HPT121 reported as wrong because TDS was left out. It is right |
| 8 | Loan agreement (Word): terms, covenants, default, inconsistencies | Yes | **Partly**: amount, rate, instalments and default interest right | 4 / 9 | Yes, by clause | No | 0, 0 | No covenants, no security, no default events; missed 9.25% in clause 3 against 9.75% in the schedule |
| 9 | GSTR-2B export: credit available, ineligible invoices, tax against rate | Yes | **No** | 0 / 5 | Yes, to the wrong column | No | 0, 0 | Answered "The total of Rate (%) is 390". The credit available is Rs 5,08,892 |
| 10 | Zip with three files: what is in it, does the trial balance tally? | **No** | **No** | 0 / 4 | No | No | 0, 0 | Upload refused: ".zip is not an accepted evidence format" |

Both passes gave the same points on every case, so these are not unlucky answers from the model. (In the second pass case 4 was marked
"Completed" as well, with nothing reconciled.)

The two example wordings from the request were tried as well:

| Wording | Result |
|---|---|
| "reconcile this bank statement with the ledger" | Reaches the reconciliation engine, which stops: `'<' not supported between instances of 'NoneType' and 'str'` (failure 1) |
| "check depreciation against Schedule II" | Same as case 6: "nothing to follow up", and a note that the rest of what was asked could not be added |

## Top 5 failures

### 1. Bank reconciliation does not work on an ordinary bank download
Three separate faults, one behind the other:
- **The request is not recognised.** "...list the items that do **not** match" contains "do not", so the whole sentence is dropped as if
  the user had said not to reconcile. `audit_agent/agent/task_router.py:275`
- **The general chat then cannot open the attachment.** The model asks for `bank_statement.csv`; the lookup only knows the stored name.
  `audit_agent/tools/registry.py:331`
- **With other wording, the reader fails.** It takes the first line of the CSV (the bank's name) as the column headings, so the table has
  one column, and the cleaner then crashes. `audit_agent/tools/parser.py:195`, `audit_agent/tools/cleaner.py:152`.
  The same reader returns **0 rows** for the ledger with a two-line header (`parser.py:250`), although the workpaper reader
  (`audit_agent/workpapers/readers.py`) reads that same file.

### 2. The check that was asked for is never done, and the reply still says "Completed"
Cases 5, 6 and 7. There is no procedure for depreciation by Schedule II, section 40A(3), bills paid twice, PF or ESI. The general checks run
instead (do the columns add up, are rows repeated), and the rest is left to a small program the 7B model writes. In cases 5 and 6 that program
failed three times (`'Table' object is not subscriptable`), and the general checks were delivered on their own. A note at the end of the reply does say that the rest could not be added,
but the status and the first lines do not.
- No such procedure: `audit_agent/workpapers/procedures.py:1197` (the list of agents)
- Failed program replaced by the general checks: `audit_agent/workpapers/maker.py:595`
- Marked "Completed" whatever failed: `audit_agent/agent/engagement_assistant.py:1410`

This is the most dangerous one: "nothing to follow up" on a register with four wrong assets reads like a clean result.

### 3. Single words in the question decide the answer
- Case 9: "**how much** input tax credit" is taken as "add up a column", and the column that shares a word with the question is "Rate (%)".
  `audit_agent/data/planner.py:159` and `:79`. The GST engine only compares two files and has no review of one GSTR-2B.
  `audit_agent/finance/gst.py`
- Case 3: "invoice number" is on a fixed list of items, so only that item is answered and the other four questions are dropped.
  `audit_agent/agent/task_router.py:189`

### 4. Wrong statements inside delivered workpapers
- Ledger codes are treated as amounts, so the model's grouping added them up and the checker let it pass.
  `audit_agent/workpapers/readers.py:312` and `:385`
- "Carried forward" lines in a printed ledger are read as entries, which produces a false difference.
  `audit_agent/workpapers/readers.py`, `audit_agent/workpapers/procedures.py:837`
- A rule found from most rows (net pay = gross − PF − ESI − professional tax) is applied to the one employee who also has TDS.
  `audit_agent/workpapers/procedures.py:470`

### 5. PDF and Word documents can be quoted, not worked on
- Case 2: calculations on financial statements run only on spreadsheets. A PDF goes to an answerer that may only repeat text from the page, so a
  ratio or a total check cannot be produced. `audit_agent/agent/engagement_assistant.py:1078` and `:1791`, `audit_agent/agent/answering.py:112`
- Case 8: the loan review looks for 11 fixed terms and takes the first match of each, so covenants are not reported and a second,
  different interest rate is not noticed. `audit_agent/tools/loan_review.py:62` and `:119`

## Gaps against the target

| Target | Today | Missing |
|---|---|---|
| **Upload any client data in any format** | 17 file types, up to 40 MB: Excel, CSV, PDF, Word (.docx), text, JSON, images. The scan was read with every amount right | Zip, .xlsm, .doc, PowerPoint, e-mail files and Tally XML are refused (`audit_agent/platform/services.py:23`). There are three separate table readers of different quality, so a file that works in one part of the app fails in another |
| **Agents for each audit area** | Trial balance, ledger, balances and ageing, amortisation, tie-out, arithmetic, reconciliation; a team for financial statements in Excel; GST and lease engines | No agent for fixed assets, payroll, tax (TDS, 40A(3)), review of GST credit, loans and covenants beyond fixed terms, revenue, purchases or inventory. The reconciliation engine fails on case 4 |
| **Workpapers prepared by AI, reviewed by me** | The chat makes an Excel file with sign-off boxes. A separate workpaper register has draft, review and approval steps | The two are not connected: a file made in the chat never enters the review register (`audit_agent/platform/artifacts.py:161`, `audit_agent/platform/services.py:656`). No workpaper in this benchmark could be used without rework. One audit firm's name is fixed in the code (`audit_agent/workpapers/maker.py:384`) |
| **Client communication inside the tool** | A client portal exists with document requests, uploads, messages, deliverables and activity (`audit_agent/web/platform_api.py:1757`) | The chat cannot use it: a finding cannot become a question or a document request to the client. The portal was not tested in this benchmark, only read in the code |

## What this suggests fixing first
1. Never mark a reply "Completed" when the check that was asked for was not done. Say what was not done.
2. One table reader for the whole application, the one the workpapers use, with page totals and code columns handled. Then the bank reconciliation.
3. Let the question decide the procedure by its meaning, not by single words, and hold each part of the question against the reply.
4. Zip upload: unpack on this computer and treat each file as its own evidence.
5. Calculations on PDF statements through the same checked engine as Excel.

## How it was done, and its limits
- `python benchmark/generate.py` writes the files and the answer key; all names, tax numbers and figures are invented and the planted errors are
  checked in code. `python benchmark/run.py` starts a separate copy of the application on an empty temporary workspace, signs in, uploads, asks,
  and saves every reply and file in `benchmark/results/` (not kept in git). No real engagement was touched and nothing left the computer.
- Each question was asked twice in a new chat, with no follow-up. A user who rephrases or asks again could get further.
- The runner's own count is only a first look and is sometimes too kind: it gives payroll 2 of 5 because a correct figure for one employee happens
  to be another employee's pay, and the invoice 2 of 5 because the supplier's name is inside a quotation. The points above are counted by reading.
- The files are clean compared with real ones: one good scan, small tables, no passwords, no handwriting. Real client files will be harder.
- It calls the same addresses as the page but does not click through the page itself.
