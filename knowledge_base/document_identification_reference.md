# Document Identification Reference

GenesisAI identifies an uploaded PDF or scanned document by the jargon it
contains. `read_pdf` returns `document_type`, `document_label` and a
`document_type_confidence` (0-1); `classify_document(text)` can be called on
any extracted text. Use the identified type to route the file: a bank
statement goes to reconciliation, an invoice to AP testing, an agreement to
contract review.

The document types the bot knows, and the vocabulary that signals each:

## Bank statement  (`bank_statement`, category: financial_record)
- **Titles / anchors:** statement of account, account statement, bank statement, statement period, transaction details
- **Strong signals:** opening balance, closing balance, available balance, running balance, statement period, ifsc, ifsc code, micr, value date, post date, withdrawal amt, deposit amt, debit amount, credit amount, neft, rtgs, imps, upi, ach, swift, iban, sort code, routing number, cheque no, chq no, narration, customer id, cif no
- **Supporting terms:** account number, account no, a/c no, branch, statement, balance, withdrawal, deposit, debit, credit, transaction, date, particulars, overdraft, interest credited, minimum balance, ledger balance

## Rent / lease agreement  (`rent_agreement`, category: legal_agreement)
- **Titles / anchors:** rent agreement, lease agreement, rental agreement, lease deed, leave and license, tenancy agreement, rent deed
- **Strong signals:** lessor, lessee, landlord, tenant, demised premises, leased premises, monthly rent, security deposit, lock-in period, lock in period, leave and license, licence fee, license fee, tenancy, rent free period, escalation clause, notice period, vacate the premises, quiet enjoyment
- **Supporting terms:** rent, lease, premises, deposit, term, renewal, maintenance, landlord, property, possession, month, per month, schedule of property

## Loan agreement  (`loan_agreement`, category: legal_agreement)
- **Titles / anchors:** loan agreement, loan cum hypothecation, facility agreement, credit agreement, sanction letter
- **Strong signals:** borrower, lender, co-borrower, guarantor, principal amount, loan amount, rate of interest, interest rate, emi, equated monthly installment, repayment schedule, tenure, disbursement, moratorium, hypothecation, prepayment, foreclosure, default, collateral, margin money
- **Supporting terms:** loan, interest, repayment, installment, instalment, principal, sanction, security, mortgage, amount, monthly, due

## Service / vendor agreement  (`service_agreement`, category: legal_agreement)
- **Titles / anchors:** service agreement, master service agreement, consultancy agreement, vendor agreement, supply agreement, statement of work
- **Strong signals:** service provider, scope of work, deliverables, service level, statement of work, consideration, term of this agreement, indemnification, limitation of liability, force majeure, intellectual property, milestones, the client, the vendor, the contractor
- **Supporting terms:** services, agreement, term, payment terms, confidentiality, warranty, obligations, termination, governing law, parties, effective date

## Employment agreement / offer letter  (`employment_agreement`, category: legal_agreement)
- **Titles / anchors:** employment agreement, appointment letter, offer letter, contract of employment, letter of appointment
- **Strong signals:** employee, employer, appointment, designation, probation period, notice period, ctc, cost to company, annual compensation, gross salary, date of joining, working hours, non-compete, garden leave, appraisal
- **Supporting terms:** salary, position, role, benefits, leave, termination, company, reporting, compensation, duties, confidentiality

## Non-disclosure agreement  (`nda`, category: legal_agreement)
- **Titles / anchors:** non-disclosure agreement, nda, confidentiality agreement, mutual non-disclosure
- **Strong signals:** disclosing party, receiving party, confidential information, non-disclosure, trade secrets, proprietary information, permitted purpose, return or destroy, residual knowledge
- **Supporting terms:** confidential, disclosure, information, obligations, term, parties, agreement, breach, injunctive relief

## Sale / purchase agreement  (`sale_purchase_agreement`, category: legal_agreement)
- **Titles / anchors:** sale deed, agreement to sell, sale agreement, purchase agreement, conveyance deed, deed of sale
- **Strong signals:** vendor, purchaser, sale consideration, conveyance, title deed, absolute owner, free from encumbrances, sale price, earnest money, possession of the property, registration of the sale
- **Supporting terms:** sale, purchase, property, consideration, buyer, seller, schedule, transfer, stamp duty, registration

## Invoice / tax invoice  (`invoice`, category: financial_record)
- **Titles / anchors:** tax invoice, invoice, commercial invoice, proforma invoice, bill of supply
- **Strong signals:** invoice number, invoice no, invoice date, bill to, ship to, hsn code, sac code, place of supply, amount in words, total amount due, po number, purchase order no, taxable value, grand total, e-invoice, irn, qr code
- **Supporting terms:** invoice, bill, quantity, unit price, rate, amount, subtotal, tax, discount, total, description, due date, gst, vat

## Purchase order  (`purchase_order`, category: financial_record)
- **Titles / anchors:** purchase order, po no, p.o. number
- **Strong signals:** purchase order no, po number, p.o. number, delivery date, ship to, bill to, vendor code, buyer, requisition, delivery terms, payment terms, order quantity
- **Supporting terms:** order, quantity, unit price, vendor, supplier, item, description, rate, amount, total, delivery

## GST / tax document  (`gst_tax_document`, category: financial_record)
- **Titles / anchors:** gstr, gst return, form 16, form 26as, tds certificate, income tax return, challan
- **Strong signals:** gstin, cgst, sgst, igst, cess, hsn summary, input tax credit, tds, tcs, tan, assessment year, form 16, form 26as, form 16a, pan of the deductee, challan identification number, cin, arn
- **Supporting terms:** gst, tax, pan, financial year, deducted, deposited, return, taxable, exempt, liability, refund

## Financial statement  (`financial_statement`, category: financial_record)
- **Titles / anchors:** balance sheet, profit and loss, profit & loss, income statement, statement of financial position, cash flow statement, statement of profit and loss
- **Strong signals:** balance sheet, profit and loss account, statement of financial position, non-current assets, current liabilities, shareholders funds, equity and liabilities, retained earnings, cash flow from operating, earnings per share, accumulated depreciation, reserves and surplus, comprehensive income
- **Supporting terms:** assets, liabilities, equity, revenue, expenses, depreciation, net profit, gross profit, capital, provisions, notes to accounts

## Trial balance / general ledger  (`trial_balance`, category: financial_record)
- **Titles / anchors:** trial balance, general ledger, ledger account, day book
- **Strong signals:** trial balance, general ledger, ledger account, opening balance, closing balance, debit balance, credit balance, group summary, voucher type, ledger name, under group
- **Supporting terms:** debit, credit, balance, account, ledger, amount, particulars, total, opening, closing

## Payslip / salary slip  (`payslip`, category: financial_record)
- **Titles / anchors:** payslip, pay slip, salary slip, pay advice, earnings statement
- **Strong signals:** basic pay, basic salary, house rent allowance, hra, gross earnings, net pay, net salary, take home, provident fund, esi, professional tax, pay period, employee code, uan, lop, loss of pay
- **Supporting terms:** salary, earnings, deductions, allowance, gross, net, pay, employee, designation, department, bank account

## Payment receipt  (`receipt`, category: financial_record)
- **Titles / anchors:** receipt, payment receipt, money receipt, cash receipt, received with thanks
- **Strong signals:** received with thanks, received from, payment received, receipt no, receipt number, paid by, mode of payment, on account of, being the amount, rupees only
- **Supporting terms:** receipt, received, amount, paid, payment, date, cash, cheque, towards, signature

## Auditor's report  (`audit_report`, category: assurance)
- **Titles / anchors:** independent auditor's report, auditors report, auditor's report
- **Strong signals:** in our opinion, true and fair view, material misstatement, reasonable assurance, basis for opinion, key audit matters, going concern, responsibilities of management, standards on auditing, we have audited
- **Supporting terms:** opinion, audit, financial statements, report, accounting policies, management, fraud, error, assurance, compliance

## Insurance policy  (`insurance_policy`, category: legal_agreement)
- **Titles / anchors:** policy schedule, insurance policy, certificate of insurance
- **Strong signals:** policy number, sum assured, sum insured, premium amount, insured, policyholder, nominee, beneficiary, coverage, exclusions, grace period, maturity benefit, proposer, date of commencement
- **Supporting terms:** policy, premium, insurance, coverage, insured, claim, benefit, term, renewal, proposal

## Utility bill  (`utility_bill`, category: financial_record)
- **Titles / anchors:** electricity bill, utility bill, energy bill, water bill, gas bill, telephone bill
- **Strong signals:** meter reading, units consumed, previous reading, current reading, consumer number, connection number, sanctioned load, billing period, due date, bill amount, tariff, meter number
- **Supporting terms:** bill, consumption, units, charges, due, amount, consumer, connection, period, arrears

## Any legal agreement
If a specific agreement type is not matched but the document carries contract
boilerplate — this agreement, whereas, now therefore, in witness whereof, hereinafter, the parties, governing law, jurisdiction, arbitration, stamp paper, executed on, witnesseth — it is classified as an
`other_agreement` so it still reaches contract review rather than being dropped.

## Scanned documents
Image-only (scanned) PDFs have no text layer. `read_pdf` detects the empty or
low-confidence text, renders each page with Poppler and runs Tesseract OCR,
then classifies the recognised text. The `extraction_confidence` reflects the
OCR word confidence; `overall_confidence` combines reading and identification.