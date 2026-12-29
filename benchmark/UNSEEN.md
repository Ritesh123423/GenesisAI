# 30 unseen requests

Every request was asked once, in the order below, of the finished program with the local model `qwen2.5-coder:7b` on the 16 GB Mac.
The requests stand in this file only; a test fails when one of them appears in the code of the application.
The files are made up by `benchmark/unseen_files.py`, which also works out the right figures from its own lists, without any code of the application.
`benchmark/unseen.py` asks the requests and holds the workbooks against those figures. "↳" is a further message in the chat of the request above it.

## The score of the first try

**7 right, 11 partly right, 12 wrong.** Four replies said Completed although something was missing or spoiled (1, 12, 20, 23).
Request 1 was first noted as right; a closer look at the workbook showed that its figures are white on white, so it was put down to partly.

- right: every figure and every row, the formatting as asked, and a status that is true
- partly: the figures are right, but a part is missing or the status is not true
- wrong: the table does not answer the request, or there is none

| No. | File | Request | First try | What came out |
|---|---|---|---|---|
| 1 | rent_register.xlsx | landlord wise kitna rent diya aur kitna TDS kata, ek sheet me nikalo. heading navy blue, uske text white me | partly | 4 landlords and both totals right, navy header with white text, but the figures below are white too and cannot be read; the reply says Completed |
| 2 | ↳ | TDS 10 percent katna tha. expected TDS aur short deduction ke do column aur jod do | wrong | no table after 4 tries; said so, workbook left as it was |
| 3 | rent_register.xlsx | Which leases run out before 30 September 2026? List the property with its end date and put borders around every cell. | right | the 4 leases, borders on every cell |
| 4 | purchase_bills.csv | supplier wise net amount, GST aur abhi kitna dena baaki hai, jiska sabse zyada baaki ho wo pehle aaye | right | 6 suppliers in the right order, balance due right |
| 5 | purchase_bills.csv | Give me the bills over Rs 2,00,000 gross on which nothing has been paid yet. Name the sheet Unpaid bills. | partly | the 4 right bills on the sheet “Unpaid bills”, but the reply calls words of the request unanswered |
| 6 | ↳ | font Arial kar do aur amounts lakh wale comma ke saath dikhao | partly | Arial and lakh commas are there, but the reply says one of them is not |
| 7 | purchase_bills.csv | spend by nature and each one's share of the total, with a bar chart | right | 5 natures, shares and bar chart |
| 8 | purchase_bills.csv | क्या कोई बिल दो बार दर्ज हुआ है? उनकी सूची बनाओ | wrong | lists 42 bills instead of the 4 double entries; Partial |
| 9 | travel_claims.xlsx | Team-wise claimed against passed, and how much was disallowed. Make the total row bold with a grey background. | right | 3 teams, disallowed amounts, bold grey total |
| 10 | travel_claims.xlsx | jin claims pe kisi ne approve nahi kiya unki list chahiye | wrong | tested “Passed = 0” instead of the empty approver and says no such claim exists; there are 8 |
| 11 | travel_claims.xlsx | I need passed amounts per staff member with the months running across the top | wrong | only April and May of 12 months |
| 12 | travel_claims.xlsx | हर कर्मचारी ने कुल कितना दावा किया और कितना पास हुआ, हेडर नारंगी रंग का रखो | partly | figures right, header red instead of orange, and the reply says Completed |
| 13 | loan_balances.xlsb | Borrowings ka working paper banao: opening, drawn, repaid, closing as per client, closing recomputed aur difference. header dark blue | partly | balances and header right; closing recomputed and its difference are missing, and the reply does not say so |
| 14 | ↳ | bank confirmation aur auditor initials ke khaali column bhi chahiye | right | both empty columns added |
| 15 | ↳ | Canara Bank closing should be 18,40,000 | right | figure corrected, total and interest followed, log kept |
| 16 | loan_balances.xlsb | work out one year's interest for each lender on the average of opening and closing balance at the given rate | partly | all 5 interest figures right, but the reply calls the average not confirmed |
| 17 | stock_take.xlsx | Match the book stock with the physical count and show me the shortage or excess for each item in quantity and in value | partly | all 12 items right, but the reply calls two columns not confirmed |
| 18 | ↳ | sirf wahi items rakho jinme farak hai, header peela kar do | partly | the 4 items and the yellow header right, with the same false warnings |
| 19 | stock_take.xlsx | godown ke hisaab se stock ki value, neeche grand total, sheet ka naam Stock Summary | wrong | one row per item instead of per godown |
| 20 | two_year_tb.xlsx | Compare both years ledger by ledger, change in amount and in percent, and mark whatever moved by more than 25% | partly | both years and both changes right; the mark for more than 25% is left empty, and the reply says Completed |
| 21 | two_year_tb.xlsx | head wise total dono saal ka, rupees in lakhs me | partly | all 5 totals right in lakhs, but the reply says the lakhs are missing |
| 22 | two_year_tb.xlsx | the five biggest ledgers this year, whichever side they are on | wrong | 2 of the 5 biggest ledgers |
| 23 | two_year_tb.xlsx | sirf expenses ka lead schedule chahiye dono saal ke saath, W/P ref aur remarks blank chhodna | wrong | one line for all expenses instead of 9 ledgers, and the reply says Completed |
| 24 | statutory_payments.csv | kaunse statutory dues late jama hue aur kitne din ki deri hui | wrong | counts the days to the year end for all 36 payments |
| 25 | statutory_payments.csv | Month by month, PF in one column and ESI in the next | right | 12 months, both columns |
| 26 | statutory_payments.csv | अभी तक किन महीनों का पैसा जमा नहीं हुआ है? | wrong | lists every month instead of the 2 open payments |
| 27 | sales_two_branches.xlsx | dono branch ki sales ek saath jodo aur customer wise total do, branch ka column bhi ho | partly | all figures of both branches right, but the reply calls the South column not confirmed |
| 28 | sales_two_branches.xlsx | See if quantity times rate gives the value on every invoice and list the ones where it does not | wrong | no table after 4 tries; said so |
| 29 | sales_two_branches.xlsx | mahine ke hisaab se North aur South ki sales side by side, header freeze kar do | wrong | 4 invoices instead of 12 months |
| 30 | insurance_policies.csv | 31 March 2026 ko kitna premium prepaid hai, har policy ka hisaab dikhao | wrong | shows the premium used up, not the part paid in advance |

## A second set of 12 new requests

Written after the causes behind the first score were fixed, on 3 new made-up files, and asked once before anything was changed for them.

**4 right, 1 partly right, 7 wrong.** One reply said Completed although it was wrong (42).

| No. | File | Request | First try | What came out |
|---|---|---|---|---|
| 31 | debtors.csv | invoice date se 90 din se zyada purane bills ki list do jinka paisa abhi baaki hai, kitna baaki hai wo bhi dikhao | wrong | lists all 34 bills older than the limit, paid ones too, and without their numbers; Partial for another reason |
| 32 | ↳ | in bills ka customer wise total bhi ek alag sheet me daal do | wrong | no sheet added; said so |
| 33 | fixed_deposits.xlsx | Which deposits mature in the next financial year and what is their principal? Put the earliest first. | wrong | 2 of the 4 deposits: the next year was read as the current one; Partial |
| 34 | fixed_deposits.xlsx | हर बैंक में कुल कितनी राशि जमा है और उस पर कितना ब्याज बुक हुआ? हेडर गहरा हरा, अक्षर सफेद | right | 4 banks, both totals, dark green header with white text |
| 35 | project_costs.xlsx | compare actual spend with the budget for every project and show the overrun or saving, call the sheet Budget vs Actual | wrong | the budget is counted once for every payment; marked as not confirmed, Partial |
| 36 | ↳ | jo projects budget se upar gaye sirf wahi rakho | wrong | nothing changed; said so |
| 37 | project_costs.xlsx | cost heads across the top, projects down the side, amounts spent in the cells | wrong | a list of 45 payments instead of a grid; said so |
| 38 | debtors.csv | salesperson ke hisaab se collection percentage nikalo, sabse kam wala upar | right | 3 salespeople, lowest first |
| 39 | fixed_deposits.xlsx | work out a full year's simple interest at the given rate on every deposit and show me where the booked interest is different | right | 7 deposits, the 3 differences shown |
| 40 | debtors.csv | top 3 customers by sales with a pie chart | partly | the 3 customers are right, but there is no pie chart; said so |
| 41 | debtors.csv | Is any invoice number missing from the series? | right | both missing numbers |
| 42 | project_costs.xlsx | किन वेंडरों को कुल बीस लाख से ज़्यादा का भुगतान हुआ? वेंडर वार जोड़ दिखाओ | wrong | 20 lakh was read as 2 lakh and held against single payments; a second table has the right totals, but the reply says Completed |

## A third set of 10 new requests

Written after the causes of the second set were fixed, on 2 new made-up files and 4 of the earlier ones, and asked once before anything was changed for them.

**3 right, 4 partly right, 3 wrong.** Two replies said Completed although they were wrong (44, 51).

| No. | File | Request | First try | What came out |
|---|---|---|---|---|
| 43 | staff_salaries.xlsx | department wise kitne log hain aur basic plus HRA ka total kitna hai, header purple rang ka | right | 3 departments, head count and total, purple header |
| 44 | staff_salaries.xlsx | PF should be 12% of basic. Check it for each employee and list the wrong ones with the difference | wrong | held PF against the 1,800 ceiling instead of the 12% the request names, and listed all 14 employees; the reply says Completed |
| 45 | ↳ | sheet ka naam PF errors rakho aur header laal kar do | partly | name and red header done, but the reply says something is not in the workbook |
| 46 | staff_salaries.xlsx | सबसे ज़्यादा तनख्वाह वाले तीन कर्मचारी कौन हैं? नेट पे के साथ दिखाओ | partly | the 3 right employees with their net pay, but ranked by HRA and the sheet is named after HRA |
| 47 | fixed_assets.csv | har asset ka depreciation nikalo opening WDV par given rate se, closing WDV bhi dikhao | right | 8 assets, depreciation and closing value |
| 48 | fixed_assets.csv | Which assets were bought during April 2025 to March 2026? Show the cost with a total and give the header a light green fill | right | the 3 assets, total, light green header |
| 49 | two_year_tb.xlsx | only assets, liabilities and equity, totals for both years side by side, no income or expenses | partly | all 3 totals right, but the reply calls three parts of the request unanswered |
| 50 | debtors.csv | customer wise unpaid amount ko due date se 0-60, 61-120, 121-180 aur 180 se upar din me baanto, 31 March 2026 tak | wrong | no table after 4 tries; said so |
| 51 | purchase_bills.csv | महीने के हिसाब से खरीद की नेट रकम और GST का जोड़ दो, साथ में एक लाइन चार्ट | wrong | one row for each bill instead of each month; the reply says Completed |
| 52 | travel_claims.xlsx | average claim and the highest single claim for every expense head, with thin borders everywhere | partly | all 4 lines and the borders right, but the reply says the borders are missing |

## Asked again after the fixes

**These are no longer unseen requests.** The causes behind the wrong answers were fixed in general code, tested with other names and other wordings, and then the same 52 requests were asked again of the real 7B model. This shows that the causes found are gone. It does not show how a wording nobody has tried yet will fare: for that, only the first tries above count.

| Set | First try, unseen | Asked again |
|---|---|---|
| First 30 | 7 right, 11 partly, 12 wrong; 4 said Completed wrongly | 30 right |
| 12 more | 4 right, 1 partly, 7 wrong; 1 said Completed wrongly | 12 right |
| 10 more | 3 right, 4 partly, 3 wrong; 2 said Completed wrongly | 10 right |

- "Right" means: every figure worked out from the list without the application is in the table, every look asked for is in the workbook, and the reply says Completed.
- In between, the first 30 had been asked again once: 22 were right, 6 had every figure right but were called Partial, 28 was Partial, and 22 was wrong and said Completed.
- The 52 were asked again over several rounds while the last causes were being fixed, not all of them on the last version of the code. The last round found two that a late change had not covered (30 and 50, both wrong and called Completed). Both were fixed and asked once more. Since then bands of days that do not add up to the whole figure count as a fault.
- For 26 the reply names the month (Mar 2026) with the total of its two open payments, not one row for each payment. The request asks for the months, so this counts as right.
