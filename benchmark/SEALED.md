# 25 sealed requests

These requests measure the program fairly: nothing in the program may be written for them. They stand in this file only, and `tests/test_sealed_requests.py` fails when one of them, or a longer piece of one, appears in `audit_agent/`.
The files are made up by `benchmark/sealed_files.py`, which also works out the right figures from its own lists, without any code of the application.
`benchmark/sealed.py` asks every request once, in this order, of the program with the local model, and holds the workbook (or the reply, when there is none) against those figures. "↳" is a further message in the chat of the request above it.
The scores, each with the commit that was measured, are in `docs/TRACKER.md`.

- fully right: every row with every figure, nothing that was not asked for, the order and the look as asked
- partly right: some of the rows are right, or all of them with something missing or too much
- wrong: no row is right, or there is no answer (also when the program asked back)
- false Completed: the reply says Completed although the answer is not fully right

| No. | File | Request |
|---|---|---|
| 1 | far_2025_26.xlsx | category ke hisaab se opening gross block, saal ke additions, disposals aur closing gross block ka summary bana do, header dark green rakhna |
| 2 | ↳ | isme net block ka column bhi laga do aur total wali line bold karo |
| 3 | far_2025_26.xlsx | Opening gross block plus additions less disposals should give the closing gross block. Show me only the assets where it breaks and by how much. |
| 4 | far_2025_26.xlsx | इस साल जो संपत्तियाँ खरीदी गईं उनकी सूची दो, हर एक के साथ सप्लायर का नाम और बिल की रकम |
| 5 | far_2025_26.xlsx | Which additions were put to use on or after 4 October 2025? I need the asset, the date and the capitalised amount. |
| 6 | far_2025_26.xlsx | additions me bill ki rakam aur capitalise ki hui rakam ka milan karo, jahan fark hai sirf wahi dikhao fark ke saath |
| 7 | far_2025_26.xlsx | Net block by location with each location's percentage of the whole, largest first |
| 8 | payroll_register_q4.xlsx | March ka branch wise gross aur net pay kitna gaya, sheet ka naam March Payroll rakhna |
| 9 | payroll_register_q4.xlsx | Recompute net pay on every line as gross less PF, ESI, professional tax and TDS, and list the lines where the register is off |
| 10 | payroll_register_q4.xlsx | फरवरी के मुकाबले मार्च में किन कर्मचारियों का ग्रॉस वेतन बढ़ा और कितना बढ़ा? |
| 11 | payroll_register_q4.xlsx | One line per employee with the net pay of January, February and March in separate columns and a total for the quarter |
| 12 | ↳ | jinka quarter total 2 lakh se kam hai unko hata do |
| 13 | payroll_register_q4.xlsx | जिन लोगों का ग्रॉस 21,000 से ऊपर है फिर भी ईएसआई काटा गया है, उनके नाम और महीना बताओ |
| 14 | gst_purchase_register.csv | Supplier-wise taxable value, CGST, SGST and IGST with a grand total at the bottom. Blue header with white bold text please. |
| 15 | gst_purchase_register.csv | jo bills GSTR-2B me nahi aaye unka supplier, bill number aur total tax nikalo |
| 16 | ↳ | inme se jin par ITC milta hi nahi unhe nikaal do |
| 17 | gst_purchase_register.csv | हर महीने का टैक्सेबल वैल्यू और कुल जीएसटी अप्रैल से मार्च के क्रम में दिखाओ |
| 18 | gst_purchase_register.csv | Work out the GST rate of every bill from its tax and taxable value and list the ones that are not at 5, 12, 18 or 28 percent |
| 19 | gst_purchase_register.csv | जिन सप्लायरों का जीएसटीआईएन नहीं है उनके सारे बिल और उनका कुल जोड़ दो |
| 20 | gst_purchase_register.csv | How much of the input tax is eligible for credit and how much is not? Give the amount and the number of bills for each. |
| 21 | vendor_ledger.xlsx | For each vendor give me the opening balance, purchases, payments, debit notes and the closing balance, and say whether the closing is Dr or Cr |
| 22 | vendor_ledger.xlsx | 31 March 2026 ko kis vendor ka sabse zyada dena baaki hai, top 3 batao |
| 23 | vendor_ledger.xlsx | दस हज़ार रुपये से ज़्यादा के नकद भुगतान की सूची बनाओ, तारीख, वेंडर और वाउचर नंबर के साथ |
| 24 | vendor_ledger.xlsx | List the payments made in the last week of March 2026 with their dates, biggest first |
| 25 | ↳ | voucher number ka column hata do aur amount lakhs me dikhao |
