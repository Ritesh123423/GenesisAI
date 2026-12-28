# GenesisAI capability benchmark, 28 December 2026

Ten made-up client files, one realistic audit question each, asked the way the chat page asks them. This report has two runs on the same files
and questions: **before** the fixes (commit `ad04147`) and **after** them.

| | Before | After |
|---|---|---|
| Questions answered fully | 0 of 10 | **10 of 10** |
| Answered partly / not at all | 4 / 6 | 0 / 0 |
| Points (things a right answer needed) | 8 of 55 | **55 of 55** |
| Marked "Completed" | 7, none of them fully right | 10, all fully right |
| Time per question | 0 to 113 s | 0 to 1 s |
| Local model needed | in most cases | in none |

**Do not read this as "the tool is now 100% right".** The fixes were made with these ten files in view, so a full score on them was the aim and
proves only that these failures are gone. The next section, on wordings the program had not seen, says more about daily use.

## Questions it had not seen

Twice, 13 new questions were written and asked **once each**, before anything was corrected for them: other wordings, Hinglish, questions with an extra part,
and other made-up files (another bank, another company's statements, a written-down-value register, a wage sheet without rules).

| | First 13 | Second 13, after the lessons of the first |
|---|---|---|
| Completed and fully right | 5 | 4 |
| Said openly what was missing, asked back, or failed openly | 3 | 8 |
| **Marked "Completed" although a part was missing or wrong** | **5** | **1** |

- The five: the totals of two sets of statements not checked and not mentioned, three parts of an invoice skipped, the contradictions in a loan agreement skipped,
  and a Hinglish question answered with nonsense by the local model.
- The one: "Why does the bank balance differ from our books?" The model gave a loose explanation of its own and it was marked Completed.
- Each cause was then fixed in a general way (see failure 2 below). The 13 questions of the first set now all end Completed. Of the second set, 11 were asked
  again: 8 end Completed and 3 end Partial with the missing part named. The two that need the model were not asked again.
- So **expect about a third of new wordings to be answered in full at the first try**, and most others to say what is missing. A false "Completed" is
  now much rarer, but it cannot be ruled out.

## A broad request instead of a precise question

"Analyse these financial statements and client data fully and prepare the audit workpapers" used to go to the local model and returned almost nothing.
It now runs every check that applies to the files, without the model, and puts the results in one workbook.

| Asked with a broad wording, model switched off | Result |
|---|---|
| Each of the ten files alone, "please check everything here" | 55 of 55 points found, though the request names none of them |
| Eight of the files together (everything but the scan and the zip) | about 1 second, 0 calls to the model |
| 50 broad wordings (English, Hindi, Hinglish) never tried before, each read once | **39 read correctly**, 8 not recognised as broad, 3 held back as Partial because of a word the reader did not know |

- The causes behind those 11 are fixed, so all 50 are read correctly now. Expect **about one in five new wordings to need another try**; a wording that is not
  recognised goes where it went before, to the narrower checks or the model.
- The planted errors were known when the review was written, so 55 of 55 shows that nothing is lost on the way, not how it does on a real client's files.
- While testing, a PDF of more than 100 pages was marked Completed though only the first 100 pages are read. Such a file, a scanned page bound into a PDF with
  text, and any other document read only in part now end as Partial, with the reason, in the full review and in the narrow checks.
- Not covered: TDS has no check, professional tax is tested only when the client's rules are among the files, and entries picked for the audit sample still have to be vouched by a person.

## Results, before and after

"Points" is counted by reading each answer against the answer key. Both runs were done twice with the same result.

| # | File and question | Before | After | What the answer now says |
|---|---|---|---|---|
| 1 | Trial balance (Excel): does it tally, which accounts look wrong? | 2 / 4 | **4 / 4** | Difference of 27,000, the suspense account, both balances on the wrong side |
| 2 | Balance sheet and P&L (PDF): check totals, current ratio, net margin | 0 / 5 | **5 / 5** | One wrong total (1,293.60, should be 1,283.60); current ratio and margin for both years |
| 3 | Scanned invoice (image): supplier, number, date, total, is the GST right? | 1 / 5 | **5 / 5** | All five; the total is 900.00 too high |
| 4 | Bank statement (CSV) with the ledger: reconcile | 0 / 8 | **8 / 8** | Every open item, and a proof that they explain the whole difference |
| 5 | General ledger, messy headers: bills paid twice, cash above Rs 10,000 | 0 / 6 | **6 / 6** | Two bills paid twice; four cash cases, one of them split over two payments on a day |
| 6 | Fixed asset register: depreciation against Schedule II | 0 / 4 | **4 / 4** | The four wrong assets, each with its reason |
| 7 | Payroll: PF, ESI, net pay against the rules sheet | 1 / 5 | **5 / 5** | The five wrong employees; nobody else is raised |
| 8 | Loan agreement (Word): terms, covenants, default, inconsistencies | 4 / 9 | **9 / 9** | Adds covenants, security, default events, and 9.25% in clause 3 against 9.75% in the schedule |
| 9 | GSTR-2B export: credit available, ineligible invoices, tax against rate | 0 / 5 | **5 / 5** | Credit of 508,892; two ineligible invoices; two with the wrong tax |
| 10 | Zip with three files: what is in it, does the trial balance tally? | 0 / 4 | **4 / 4** | The files, what each one is, and the agreement of the trial balance |

Small faults that remain: one item name on the scan is read as "Spring. washers", and the reply on the bank reconciliation is long.

## The top five failures, and what was done

### 1. A reply said "Completed" when the check was not done (fixed)
- The message is now split into the pieces of work it asks for, and each engine reports which pieces it really carried out. Whatever nobody carried
  out is listed first in the reply, under "Not finished. Still missing", and the status is Partial. `audit_agent/agent/completion.py`, `audit_agent/workpapers/asked.py`
- With files attached, **an engine has to stand behind the reply**. The local model's own words about a file are never Completed, and a part of the program that
  forgets to say what it did ends as Partial, not as Completed.
- If only part of a question can be checked, that part is done, also when the local model is switched off, and the rest is named.

### 2. The check that was asked for did not exist, or single words decided the answer (fixed for the areas below)
- New checks that need no model: depreciation by Schedule II (straight line and written down value), PF, ESI, professional tax and net pay, bills paid twice,
  cash above section 40A(3), GST credit and tax rates, agreement of a trial balance. `audit_agent/workpapers/audits.py`, `checks.py`
- The question is matched by meaning in English and Hinglish, every part of it, not by its first known word.

### 3. Bank reconciliation failed on an ordinary bank download (fixed)
- One table reader for headings on any line or over two lines, page totals and code columns. `audit_agent/workpapers/readers.py`, `audit_agent/tools/bank_books.py`
- Tried with five layouts of the same bank month (two columns, one signed column, a Dr/Cr column, "45,000.00 Dr", a type column): the same right result each time.

### 4. PDF and Word documents could be quoted but not worked on (fixed for statements, invoices and loan agreements)
- Totals and ratios are worked out from PDF statements, the arithmetic of an invoice from a scan, and conflicts between the clauses and the schedule of an
  agreement. `audit_agent/workpapers/documents.py`, `audit_agent/tools/loan_review.py`

### 5. Zip files were refused (fixed)
- A zip is opened on this computer. Each file in it becomes its own evidence in the same engagement; what cannot be used is named with the reason.
  Limits: 200 files, 40 MB each, 200 MB in all. `audit_agent/platform/archives.py`

## Gaps against the target

| Target | Today | Still missing |
|---|---|---|
| **Upload any client data in any format** | Excel (also .xlsm), CSV, PDF, Word (.docx), text, JSON, images, zip | .doc, PowerPoint, e-mail files and Tally XML |
| **Agents for each audit area** | Trial balance, ledger, balances and ageing, amortisation, fixed assets, payroll, cash limits, GST credit, bank reconciliation, statements, loans, leases | TDS, revenue, purchases and inventory have no check of their own. The local model writes those papers, and the reply says that they are unchecked |
| **Workpapers prepared by AI, reviewed by me** | The checks make an Excel paper with every row tested and sign-off boxes | A paper made in the chat still does not enter the review register. One audit firm's name is still fixed in the code (`audit_agent/workpapers/maker.py`) |
| **Client communication inside the tool** | A client portal exists | The chat cannot turn a finding into a question to the client |

## What to do next
1. Collect real wordings from daily use. Each one that ends Partial although a check exists is a wording to add.
2. "Why does the bank differ from the books?" should start the reconciliation. Today it is answered by the model and marked Partial.
3. Give the areas without a check of their own (TDS first) the same treatment as payroll and depreciation.
4. Connect papers made in the chat to the review register.

## How it was done, and its limits
- `python benchmark/generate.py` writes the files and the answer key; all names, tax numbers and figures are invented and the planted errors are
  checked in code. `python benchmark/run.py` starts a separate copy of the application on an empty temporary workspace, signs in, uploads, asks,
  and saves every reply and file in `benchmark/results/` (not kept in git). No real engagement was touched and nothing left the computer.
- The "after" replies were read in full once. Later runs on the final code gave word for word the same replies, apart from the running number of the reconciliation.
- The files are clean compared with real ones: one good scan, small tables, no passwords, no handwriting. Real client files will be harder.
- It calls the same addresses as the page but does not click through the page itself.
- Until 29 December 2026 the questions were sent without the preferences the page adds to every message. In the real page that text marked some finished checks "Not finished"; it is now kept apart from the request. The benchmark sends it since then, with the same 55 of 55 points.
- Useful lives and rates in the checks (Schedule II, PF, ESI, section 40A(3)) are those built into the program or stated in the client's own rules sheet.
  Confirm them for the year under audit.
