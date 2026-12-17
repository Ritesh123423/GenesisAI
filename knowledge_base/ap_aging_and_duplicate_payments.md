# Accounts Payable Aging & Duplicate Payment Audit
1. Parse and clean AP ledger (`parse_tabular_file` -> `clean_dataset`).
2. Run `detect_duplicates` on `['invoice_id']` and on `['vendor', 'amount']`.
3. Run `detect_anomalies` for Z-score outliers, weekend postings, and Benford's Law.