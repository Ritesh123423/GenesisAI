# Document Routing Playbook

After `read_pdf` identifies a document, route it by type:

| Identified type | Next step |
|---|---|
| Bank statement | Parse the transaction table, then `multi_pass_reconcile` against the book. |
| Invoice / Purchase order | Extract invoice no, date, amount, GST; feed AP duplicate and 3-way match tests. |
| Trial balance / Financial statement | Load as a dataset; tie totals and run analytical review. |
| Payslip / Receipt | Extract amounts and dates as supporting evidence. |
| GST / tax document | Extract GSTIN, tax amounts; use in tax reconciliation. |
| Rent / Loan / Service / Employment / Sale / NDA / Insurance | Contract review: extract parties, dates, amounts, obligations. Never treat as transactional data. |
| Auditor's report | Reference only; do not re-perform the audit from it. |
| Utility bill | Supporting evidence for expense vouching. |
| Unidentified | Ask the user to confirm the document type before processing. |

Low confidence (`document_type_confidence` < 0.4) means confirm with the user or
the local model (`describe_for_model`) before acting on the classification.
