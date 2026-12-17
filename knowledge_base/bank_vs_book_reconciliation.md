# Bank vs Book Reconciliation Playbook
Use `multi_pass_reconcile` for standard bank-vs-book matching:
1. Pass 1: Reference number
2. Pass 2: Date + Amount
3. Pass 3: Amount only
Always export the result with `generate_excel_workpaper`.