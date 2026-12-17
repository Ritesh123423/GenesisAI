# Prompt for Codex — two defects in the new `analyzer.py` corroboration work

Copy everything below the line into Codex.

---

> **UPDATE — defect 1 below is already fixed. Do not re-fix it.**
>
> It stopped being latent: the client capability runner in
> `platform_api.py::_portal_run` cleans with `deduplicate=False`, which keeps
> the rows carrying a blank reference, so every client reconciliation raised
> the `TypeError` and returned 400. The one-line coercion from this brief was
> applied to `analyzer.py:151-152`:
>
> ```python
> left_keys  = ids(f"{(left.get(l_ref) if l_ref else '') or ''} {narration_l}")
> right_keys = ids(f"{(right.get(r_ref) if r_ref else '') or ''} {narration_r}")
> ```
>
> `tests/test_platform_api.py::TestReconciliationEngineRegressions::
> test_an_empty_reference_cell_does_not_abort_the_run` is no longer marked
> `expectedFailure` and now asserts the fix. Nothing else in `analyzer.py` was
> touched.
>
> **Defect 2 is still open** and still reproduces exactly as described: one
> pair, two candidates, the second at 0.85 confidence labelled
> `1 book rows aggregate`. Its regression test remains pinned.
>
> **One more thing worth knowing**, found while wiring the client runner.
> `ReconciliationService.run_reconciliation` passes engine options the bare
> `multi_pass_reconcile` call does not — `allow_unconfirmed_date_amount=True`,
> `date_window_days=5`, `max_combination_size=28`. On the sample data that is
> the difference between **4,348 matched** and **3,509 matched with 1,102
> unmatched**. Anything calling the engine directly must pass the same options
> or it will show figures that contradict the service. They are now kept in
> `platform_api.ENGINE_DEFAULTS`, and `TestClientAuditorParity` fails if the
> two drift apart. If you change those defaults in the service, update that
> constant in the same commit.

---

## Context

The corroboration rework in `audit_agent/tools/analyzer.py` (as of the 12:44
revision) fixes both originally reported failures. Verified:

- an amount-only pair (rent vs refund, different references, three days apart)
  is no longer auto-matched: `unmatched_left 1`, `unmatched_right 1`, 0 matched;
- `deposit_inr` / `withdrawal_inr` now resolve — `columns_used.right.amount` is
  `deposit_inr-withdrawal_inr` instead of `None-None`, giving
  `reference_exact_matches 1`, `amount_mismatches 1`, `unmatched 1/1`;
- the real sample data is unchanged: 4,362 book rows against 4,730 bank rows,
  4,348 matched, variance 0.00;
- all 64 tests pass.

Two defects were found while verifying that work. Neither is covered by a test.

**Do not change `audit_agent/web/platform_api.py`, `audit_agent/web/server.py`,
`audit_agent/web/static/index.html` or `tests/test_platform_api.py`.**

---

## 1. Crash — `TypeError` when a reference cell is empty

`analyzer.py:151`, in `_verification_candidates`:

```python
left_keys = ids((left.get(l_ref) if l_ref else "") + " " + narration_l)
```

`left.get(l_ref)` returns `None` when the reference **column exists but the cell
is empty**, which is ordinary in a bank statement. `None + " "` raises. The guard
only covers the case where `l_ref` itself is unset, not where the value is.

Minimal reproduction — four rows, no file I/O. The two residual rows share an
amount so the pair survives the blocking filter and reaches the key-building
code; the left one has an empty reference:

```python
from audit_agent.tools.analyzer import multi_pass_reconcile

book = [{"reference": "UTR001", "date": "2026-07-01", "amount": 100.0, "narration": "Supplier payment"},
        {"reference": None,     "date": "2026-07-02", "amount": 250.0, "narration": "Bank charge levied"}]
bank = [{"reference": "UTR001", "date": "2026-07-01", "amount": 100.0, "narration": "Supplier payment"},
        {"reference": "UTR777", "date": "2026-07-09", "amount": 250.0, "narration": "Service fee"}]
multi_pass_reconcile(book, bank)
```

It also reproduces on the project's own sample data:

```python
from audit_agent.tools.parser import parse_tabular_file
from audit_agent.tools.cleaner import clean_dataset
import glob
files = sorted(glob.glob("sample_audit_data/*.xlsx")) + sorted(glob.glob("sample_audit_data/*.XLSX"))
L = clean_dataset(parse_tabular_file(next(f for f in files if "Book" in f))["records"], deduplicate=False)["cleaned_records"]
R = clean_dataset(parse_tabular_file(next(f for f in files if "Statement" in f))["records"], deduplicate=False)["cleaned_records"]
multi_pass_reconcile(L, R)
```

```
File "audit_agent/tools/analyzer.py", line 1062, in multi_pass_reconcile
    queries = _verification_candidates(rem_left, rem_right, l_ref=l_ref, ...)
File "audit_agent/tools/analyzer.py", line 151, in _verification_candidates
    left_keys = ids((left.get(l_ref) if l_ref else "") + " " + narration_l)
TypeError: unsupported operand type(s) for +: 'NoneType' and 'str'
```

**Why it is not visible through the application yet.** `EvidenceService.load_records`
calls `clean_dataset(records)` with `deduplicate=True`, and on this particular
dataset deduplication happens to drop the rows carrying the empty reference. The
API route therefore still returns 201. The crash is one duplicate row, or one
`deduplicate=False` caller, away from being live — and when it fires it takes
down the whole reconciliation, not one pair.

Fix: coerce both sides to a string before concatenating, e.g.

```python
left_keys  = ids(f"{left.get(l_ref) or ''} {narration_l}")
right_keys = ids(f"{right.get(r_ref) or ''} {narration_r}")
```

Then audit the rest of the module for the same shape — `row.get(field)` fed
straight into string concatenation, `.lower()`, `.strip()` or a regex without a
`or ""`. An empty cell must never be able to abort a run.

A regression test already exists and currently fails by design:
`tests/test_platform_api.py::TestReconciliationEngineRegressions::
test_an_empty_reference_cell_does_not_abort_the_run`, marked
`@unittest.expectedFailure`. **When your fix lands it will report an unexpected
success and turn the suite red — delete the decorator, do not delete the test.**

## 2. Correctness — a one-row "aggregate" is proposed twice, at inflated confidence

The shifted-group pass beginning at `analyzer.py:1031` ("Surface exact aggregate
totals on nearby dates as review questions only") has **no minimum group size**.
Its same-date sibling at line 930 does:

```python
if not day or (len(lrows) == 1 and len(rrows) == 1):
    continue
```

Without that guard, a single left row and a single right row on dates within the
window form a "group" of one each. Reproduction:

```python
multi_pass_reconcile(
    [{"Reference": "A-1", "Date": "2026-02-01", "Amount": 55.00, "Narration": "Rent"}],
    [{"Reference": "B-2", "Date": "2026-02-04", "Amount": 55.00, "Narration": "Refund"}],
)
```

`verification_candidates` has **2 entries for one possible pair**:

| | criteria | confidence | narration |
|---|---|---|---|
| candidate 0 | `['amount']` | **0.25** | Rent / Refund |
| candidate 1 | `['grouped amount total', 'nearby dates']` | **0.85** | `1 book rows aggregate` / `1 bank rows aggregate` |

Two problems, the second more serious than the duplication:

1. The same pair is raised twice, so a reviewer works the same question twice.
2. The duplicate carries **0.85 confidence against the amount-only pass's 0.25**,
   for a pairing whose only shared attribute is the amount. A reviewer triaging
   by confidence sees a strong recommendation backed by nothing. The grouping
   pass is laundering a weak signal into a strong-looking one — the precise
   failure mode the corroboration work was meant to remove. "1 book rows
   aggregate" is also self-contradictory.

Fix: mirror the sibling's guard, after both row lists have been filtered for
rows already consumed by `grouped_left` / `grouped_right`:

```python
if len(lrows) == 1 and len(rrows) == 1:
    continue
```

A one-to-one pair is the one-to-one passes' business; the grouping pass exists
for genuine many-to-one allocation.

`tests/test_audit_agent.py::test_multi_signal_reconciliation_queries_are_review_only`
asserts only on `verification_candidates[0]`, which is why it passes today.
A pinned regression test is in
`tests/test_platform_api.py::TestReconciliationEngineRegressions::
test_a_single_row_is_not_proposed_as_a_grouped_aggregate`, also
`@unittest.expectedFailure` — **remove the decorator once it passes.**

---

## When you are done

```bash
python3 -m unittest discover -s tests
```

All tests must still pass. `tests/test_platform_api.py` now holds 47, two of
them expected failures pinning the defects above; both should flip to passing
(and need their `@unittest.expectedFailure` removed) once you fix them. Report the files
changed, the tests added, and confirm the real sample data still reconciles to
4,348 matched with variance 0.00.
