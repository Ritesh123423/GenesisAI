# Prompt for Codex — two failing reconciliation tests in `analyzer.py`

Copy everything below the line into Codex.

---

## Task

Two tests in `/Users/apple/Documents/audit-agent` fail. Both are in the matching
logic of `audit_agent/tools/analyzer.py` (`multi_pass_reconcile`). Nothing else in
the suite fails: 62 of 64 pass.

```bash
cd /Users/apple/Documents/audit-agent
python3 -m unittest tests.test_audit_agent.TestAuditAgent.test_multi_signal_reconciliation_queries_are_review_only
python3 -m unittest tests.test_platform_phase3.TestPlatformPhase3.test_reconciliation_invalid_mapping_hard_stop_and_manual_match
```

**Do not change `audit_agent/web/platform_api.py`, `audit_agent/web/server.py` or
`audit_agent/web/static/index.html`.** Those are the HTTP and UI layers and they
are finished; `tests/test_platform_api.py` (43 tests) must stay green.

---

## Failure 1 — an amount-only pair is being auto-matched

`tests/test_audit_agent.py::test_multi_signal_reconciliation_queries_are_review_only`,
final block. Reproduction:

```python
from audit_agent.tools.analyzer import multi_pass_reconcile
r = multi_pass_reconcile(
    [{"Reference": "A-1", "Date": "2026-02-01", "Amount": 55.00, "Narration": "Rent"}],
    [{"Reference": "B-2", "Date": "2026-02-04", "Amount": 55.00, "Narration": "Refund"}],
)
```

| | expected | actual |
|---|---|---|
| `summary.unmatched_left` | 1 | **0** |
| `summary.unmatched_right` | 1 | **0** |
| `summary.matched_by_date_and_amount` | 0 | **1** |
| `verification_candidates` | 1 | 1 ✓ |

The pair is consumed by pass 2 with
`match_type = "date_and_amount_window"`, `category = "Reference Mismatch"`,
`reference = None`.

The two rows share nothing but the amount: the references differ (`A-1` / `B-2`),
the narrations are unrelated (`Rent` / `Refund`) and the dates are three days
apart. Pairing a rent payment with a refund on amount alone is exactly the
conclusion an auditor must reach themselves, and both `README.md` and the test
name state the intended behaviour: amount-only and date-shifted candidates stay
**unmatched** and appear only as review candidates.

The test asserts correct audit behaviour, so fix the code, not the test. The date
window in pass 2 should require corroboration beyond the amount — a shared
reference token, or narration overlap — before it consumes a pair. A pair with no
corroborating signal belongs in `verification_candidates` and must still be
counted in `unmatched_left` / `unmatched_right`.

If you decide the test is wrong, say why in your summary before changing it.

## Failure 2 — separate debit/credit columns are not detected when the header has a suffix

`tests/test_platform_phase3.py::test_reconciliation_invalid_mapping_hard_stop_and_manual_match`.
Reproduction:

```python
left  = [{"bank_ref": "BNK1", "posting_date": "2026-10-01", "net_amount_inr": "100.00"},
         {"bank_ref": "BNK2", "posting_date": "2026-10-02", "net_amount_inr": "250.00"},
         {"bank_ref": "BNK3", "posting_date": "2026-10-03", "net_amount_inr": "500.00"}]
right = [{"utr_bank_reference": "BNK1", "value_date": "2026-10-01", "deposit_inr": "100.00", "withdrawal_inr": "0"},
         {"utr_bank_reference": "BNK2", "value_date": "2026-10-02", "deposit_inr": "200.00", "withdrawal_inr": "0"},
         {"utr_bank_reference": "BNK9", "value_date": "2026-10-05", "deposit_inr": "500.00", "withdrawal_inr": "0"}]
r = multi_pass_reconcile(left, right, left_ref_field="bank_ref", right_ref_field="utr_bank_reference")
```

| | expected | actual |
|---|---|---|
| `summary.reference_exact_matches` | 1 (BNK1) | **0** |
| `summary.amount_mismatches` | 1 (BNK2: 250 vs 200) | **0** |
| `summary.unmatched_left` | 1 (BNK3) | **3** |
| `summary.unmatched_right` | 1 (BNK9) | **0** |

The cause is visible in the returned `columns_used`:

```json
"right": {"ref": "utr_bank_reference", "date": "value_date", "amount": "None-None", "narration": null}
```

`"None-None"` means neither the positive nor the negative amount column was
found on the bank side, so every bank row has no amount and the whole right
population drops out. The left side resolves correctly to `net_amount_inr`.

The detection is at **`analyzer.py` lines 489–490**:

```python
deposit = next((c for c in cols if re.fullmatch(r"(?:deposit|deposits|deposit_amount|received|receipts|receipt_amount)", c.lower().strip())), None)
withdrawal = next((c for c in cols if re.fullmatch(r"(?:withdrawal|withdrawals|withdrawal_amount|paid|payments|payment_amount)", c.lower().strip())), None)
```

`re.fullmatch` requires the whole header to equal one of those words, so
`deposit_inr` and `withdrawal_inr` are missed. Real bank exports routinely carry a
currency or qualifier suffix: `deposit_inr`, `withdrawal_usd`, `credit_amount_inr`,
`debit_amt`, `paid_in_gbp`, `paid_out_gbp`.

Make the detection tolerate a leading or trailing qualifier while staying
deterministic and unambiguous. Suggested shape:

- match on word boundaries rather than the whole string, e.g.
  `re.search(r"(?:^|_)(deposit|deposits|received|receipt|receipts|credit|paid_in)(?:_|$)", header)`;
- when more than one column matches a side, prefer the exact word, then the
  shortest header, and record the choice in `columns_used` so the auditor can see
  it;
- keep an explicitly supplied `left_amount_field` / `right_amount_field` as an
  override that always wins;
- if a side still resolves to no amount column at all, **raise** rather than
  silently reconciling an empty population — a run that quietly drops every bank
  row is worse than a run that stops.

That last point matters: the current behaviour reported `unmatched_right: 0` for
three unmatched bank rows, which reads as a clean reconciliation when in fact
nothing on the bank side was processed.

---

## When you are done

Run the whole suite and report pass/fail counts:

```bash
python3 -m unittest discover -s tests
```

All 64 tests should pass, including the 43 in `tests/test_platform_api.py`.
Report the files you changed and, for each of the two failures, whether you
changed the code or the test and why. Do not skip or weaken a test to make it
pass.
