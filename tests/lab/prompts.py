"""Realistic chat messages for the routing lab, each labelled with where GenesisAI should send it.

Routes:
- "workpaper": audit work, analysis, checks, schedules or workings on the attached spreadsheets (any FS area).
- "bank_rec":  an explicit bank reconciliation of book against statement.
- "chat":      a question about a figure or a file, an explanation, "what is", "how much", "why".
- "direct":    hi, thanks, ok, help, what can you do.
- "report":    the user asks only for a Word, PDF or PowerPoint file (left to the report writers, not the
               model-written Excel workpaper).

``prev=True`` marks a follow-up that only makes sense after a workpaper earlier in the conversation.
``tag`` says what kind of wording the case tests (typo, hinglish, noverb, multi, followup, tricky, format, ...).

Written the way Indian audit staff type in a hurry: typos, Hinglish, no punctuation, abbreviations (TR, TP, FAR,
PPE, BRS, TB, BS, PL, AR, AP), half sentences.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Case:
    text: str
    route: str
    prev: bool = False
    tag: str = "plain"


def _many(route: str, tag: str, texts: list[str], prev: bool = False) -> list[Case]:
    return [Case(t, route, prev, tag) for t in texts]


# --------------------------------------------------------------------------- workpaper: plain English requests

WORK_PLAIN = _many("workpaper", "plain", [
    "prepare workpaper for trade receivables",
    "make a workpaper for prepaid expenses",
    "prepare the debtors ageing workpaper",
    "give me workpaper for sundry creditors",
    "prepare lead schedule for trade payables",
    "make working paper for inventory with all checks",
    "prepare fixed asset workpaper and check depreciation",
    "do the audit of prepaid expenses",
    "audit the trade receivables",
    "check the prepaid expenses schedule and find errors",
    "verify debtors balances and report exceptions",
    "review the creditors listing",
    "examine the stock register",
    "test the payroll for errors",
    "vouch the purchase register",
    "find mistakes in the debtors file",
    "find errors in the prepaid schedule",
    "identify issues in trade receivables",
    "prepare ageing analysis of debtors",
    "analyse trade receivables",
    "analyse the prepaid expenses",
    "analyze creditors and give me workings",
    "prepare movement schedule for fixed assets",
    "prepare roll forward of PPE",
    "prepare a summary of debtors party wise",
    "give me trend analysis of sales",
    "prepare variance analysis of expenses",
    "prepare ratio analysis",
    "compute the ratios from the balance sheet",
    "make a lead sheet for other current assets",
    "prepare schedule of advances to suppliers",
    "prepare schedule of security deposits",
    "make provisions workpaper",
    "check the provision for expenses",
    "audit gratuity provision",
    "prepare investment schedule",
    "check investments and their valuation",
    "audit cash in hand",
    "prepare the borrowings workpaper",
    "check interest on loans",
    "prepare loan schedule with interest",
    "check the salary register",
    "audit the payroll",
    "review employee benefit expenses",
    "audit revenue",
    "check the sales register for errors",
    "check GST on sales",
    "verify TDS deducted on expenses",
    "audit TDS payable",
    "check the GST payable balance and prepare working",
    "prepare expense analysis month wise",
    "test the purchases",
    "review accrued expenses",
    "check unexpired portion of prepaid expenses",
    "recompute the prepaid amortisation",
    "check whether prepaid expenses are correctly split between current and next year",
    "prepare the workpaper for loans and advances",
    "audit other current liabilities",
    "prepare schedule of statutory dues",
    "prepare the TR workpaper",
    "prepare TP workpaper",
    "prepare FAR workpaper",
    "make AR ageing",
    "make AP ageing",
    "prepare debtors confirmation status workpaper",
    "please prepare a proper working paper of trade receivables with all checks",
    "can you prepare a workpaper for prepaid expenses",
    "could you make the debtors workpaper",
    "i need the creditors workpaper",
    "i want a workpaper on inventory",
    "kindly prepare workings for the prepaid expenses",
    "Please do the audit work on the receivables file",
    "reconcile the debtors ledger with the trial balance",
    "reconcile prepaid schedule with the balance sheet",
    "reconcile the fixed asset register to the financial statements",
    "give top 20 creditors with balances",
    "slow moving inventory analysis",
    "check for negative balances in debtors",
    "identify credit balances in trade receivables",
    "identify debit balances in creditors",
])

# --------------------------------------------------------------------------- workpaper: typos

WORK_TYPO = _many("workpaper", "typo", [
    "prepare workpapr for prepaid expences",
    "make workpaer for recievables",
    "prepare work paper for tarde receivables",
    "prepre wp for debtors",
    "give me wokpaper of prepaid exp",
    "workpapre for creditros",
    "anlayse recievables",
    "analyse debtrs ageing",
    "chek prepaid expneses",
    "chk the debtors",
    "audt the inventry",
    "verfy the fixed asests",
    "prepair the lead schdule for TR",
    "mak the agieng of debtors",
    "ageng of trade recievables",
    "prepaid exps workpaper",
    "recievable workpaper pls",
    "payables wrkpaper",
    "do the debtor agng",
    "prepare work-paper for prepaid",
    "prepare wp for prepaid expensess",
    "give me workng paper for stock",
    "chekc salary regster",
    "find erors in tr",
    "fnd mistakes in prepaid file",
])

# --------------------------------------------------------------------------- workpaper: Hinglish

WORK_HINGLISH = _many("workpaper", "hinglish", [
    "prepaid ka workpaper bana do",
    "debtors check karo",
    "TR ka ageing bana do",
    "creditors ka working bana do",
    "prepaid expenses ka schedule bana do",
    "stock ka analysis karo",
    "fixed assets check kar do",
    "debtors me errors dhundo",
    "prepaid me galti dhundo",
    "salary register check karo",
    "TR ka workpaper chahiye",
    "mujhe prepaid ka workpaper chahiye",
    "receivables ka audit karo",
    "bhai debtors ka ageing nikal do",
    "creditors ki list check karke batao kya galat hai",
    "inventory ka working ready karo",
    "loans ka schedule bana do interest ke saath",
    "GST ka working bana do",
    "TDS check karo expenses pe",
    "prepaid wala workpaper banao",
    "debtors wala check kar do",
    "is file ka workpaper bana do",
    "isme errors dhundo",
    "TR aur TP dono ka workpaper bana do",
    "advances ka schedule banao",
])

# --------------------------------------------------------------------------- workpaper: no verb

WORK_NOVERB = _many("workpaper", "noverb", [
    "TR ageing",
    "prepaid schedule pls",
    "debtors ageing pls",
    "creditors ageing",
    "prepaid workpaper",
    "TR workpaper",
    "receivables workpaper please",
    "fixed assets lead schedule",
    "inventory analysis",
    "PPE movement",
    "debtors lead sheet",
    "payroll analysis",
    "expenses variance",
    "prepaid exp working",
    "loan schedule",
    "investments schedule",
    "advances schedule",
    "deposits schedule",
    "provisions working",
    "GST working",
    "TDS working",
    "debtors party wise summary",
    "TR ageing bucket wise",
    "prepaid expenses current non current split",
])

# --------------------------------------------------------------------------- workpaper: several things in one message

WORK_MULTI = _many("workpaper", "multi", [
    "analyse BS and PL and give TR workpaper with ageing",
    "prepare TR workpaper with ageing and top 10 debtors",
    "check prepaid and debtors and give workpapers",
    "analyse the balance sheet and prepare lead schedules",
    "prepare debtors ageing and find credit balances",
    "make prepaid workpaper and also check the amortisation",
    "prepare the creditors workpaper, find debit balances and old balances",
    "do ageing of TR and also prepare confirmation list",
    "analyse sales and purchases and give variance",
    "prepare FAR workpaper with additions, deletions and depreciation check",
    "check TDS and GST on expenses and give working",
    "prepare loans workpaper and recompute interest",
    "analyse debtors and creditors and give me one workpaper",
    "give me TR workpaper with ageing, provision for doubtful debts and top debtors",
    "check the stock register, find negative stock and slow moving items",
])

# --------------------------------------------------------------------------- workpaper: follow-ups after an earlier workpaper

WORK_FOLLOWUP = _many("workpaper", "followup", [
    "give me again for prepaid expenses",
    "same for debtors",
    "same for creditors",
    "redo",
    "redo it",
    "now TR also",
    "now for creditors",
    "do the same for inventory",
    "same way for fixed assets",
    "again for payables",
    "once more",
    "rerun with prepaid",
    "TR also",
    "creditors too",
    "now prepaid",
    "do it for TP as well",
    "same thing for loans",
    "repeat for advances",
    "make it again",
    "try again",
    "do it again with ageing",
    "now do for stock",
    "ab debtors ka bhi",
    "same debtors ke liye",
    "ek baar aur bana do",
    "phir se bana do",
    "redo for prepaid",
    "instead do it for creditors",
    "next prepaid",
    "and debtors?",
], prev=True)

# --------------------------------------------------------------------------- bank reconciliation

BANK = _many("bank_rec", "bank", [
    "reconcile the bank book with the bank statement",
    "prepare bank reconciliation statement",
    "do the bank reco",
    "prepare BRS",
    "BRS please",
    "reconcile bank",
    "perform bank reconciliation for march",
    "match the bank statement with the cash book",
    "match bank statement against ledger",
    "bank reco karo",
    "bank reconcilation bana do",
    "prepare bank reconcilation",
    "I need the bank reconciliation workpaper",
    "give me the bank reco workpaper",
    "reconcile HDFC bank book with statement",
    "bank and book reconciliation",
    "please reconcile the bank ledger and bank statement",
    "do brs for icici account",
    "reconcile book vs bank",
    "run the bank reconciliation",
])

# --------------------------------------------------------------------------- chat: questions

CHAT = _many("chat", "question", [
    # One list or one trend asked on its own is answered in chat by the data engines (a design choice).
    "top 10 debtors",
    "sales trend",
    "what is the total of trade receivables?",
    "how much is prepaid expenses",
    "what is the prepaid balance as per schedule?",
    "which debtor has the highest balance?",
    "what is ageing?",
    "what is a lead schedule",
    "why is prepaid expense an asset?",
    "explain the ageing buckets",
    "how many debtors are there",
    "how many sheets are in the TR file",
    "what does this file contain",
    "what is in the prepaid file?",
    "is the debtors balance matching with TB?",
    "are there any credit balances in debtors?",
    "does the prepaid schedule tie to the balance sheet?",
    "who is the largest creditor",
    "when was the prepaid insurance paid",
    "what is the closing balance of debtors as on 31 march 2026",
    "tell me the total prepaid amount",
    "explain prepaid expenses accounting",
    "what is Ind AS 109 provision for doubtful debts",
    "how is expected credit loss calculated",
    "what is the difference between prepaid and advance",
    "why are debtors more than last year?",
    "what are the audit procedures for receivables",
    "what procedures should i do for prepaid expenses",
    "how should i audit inventory",
    "can you explain the TR file",
    "tell me about the debtors ageing file",
    "what is the GST rate on services",
    "what is section 194J TDS rate",
    "is TDS applicable on rent",
    "how much TDS is deducted",
    "what is the materiality for this audit",
    "which file is the prepaid schedule",
    "what columns are there in the debtors file",
    "is there any debtor older than 365 days?",
    "how much is outstanding for more than 180 days?",
    "what does the workpaper show",
    "why did you mark this as exception",
    "prepaid ka balance kitna hai",
    "debtors ka total kya hai",
    "TR me sabse bada party kaun hai",
    "ye file me kya hai",
    "prepaid kya hota hai",
    "whats the total debtors",
    "wat is the prepaid amt",
    "total of creditors",
    "debtors total?",
    "prepaid balance?",
    "what is the amount of loans as per the schedule?",
    "what is the depreciation rate for plant and machinery",
    "explain what you did in the last workpaper",
    "what is the status of debtor confirmations",
    "how did you calculate the ageing",
    "is the inventory valued at lower of cost and NRV?",
    "what is cut-off testing",
    "what is vouching",
    "what should be the provision for doubtful debts?",
    "how much is the GST payable",
])

# Questions that contain an area word or a work word and must still stay a question.
CHAT_TRICKY = _many("chat", "tricky", [
    "what is the prepaid balance as per schedule?",
    "what is the ageing of debtors as per the file?",
    "how much is the variance in expenses?",
    "is the workpaper ready?",
    "what is a workpaper",
    "what is lead schedule for debtors?",
    "which schedule shows the prepaid expenses",
    "does the TR ageing include retention?",
    "why is the ageing showing negative?",
    "how is the movement in PPE computed?",
    "what does trend analysis mean",
    "can you tell me the total of the debtors ageing",
    "explain the roll forward of fixed assets",
    "tell me the top 5 debtors",
    "what are the ratios i should compute for this company?",
    "is the debtors ledger reconciled with the TB?",
    "how do i reconcile debtors with the balance sheet?",
    "who prepared this schedule?",
    "what is the summary of the TR file",
    "were there any errors in the prepaid file?",
], prev=True)

# --------------------------------------------------------------------------- direct: greetings, thanks, help

DIRECT = _many("direct", "direct", [
    "hi",
    "hello",
    "hey",
    "namaste",
    "good morning",
    "hi!",
    "help",
    "help me",
    "what can you do",
    "what can you do?",
    "what all can you help me with",
    "how can you help me",
    "who are you",
    "what are your capabilities",
    "tell me about yourself",
    "hi what can you do",
    "thanks",
    "thank you",
    "thanks a lot",
    "ok",
    "okay",
    "ok great",
    "great thanks",
    "cool",
    "thnx",
    "ty",
    "dhanyavad",
    "theek hai",
    "nice",
    "perfect, thanks",
])

DIRECT_AFTER = _many("direct", "direct", [
    "thanks",
    "ok",
    "great",
    "ok thanks",
    "thanks that's good",
], prev=True)

# --------------------------------------------------------------------------- report only: Word, PDF, PowerPoint

REPORT = _many("report", "format", [
    "give me the debtors workpaper in word",
    "prepare the prepaid workpaper as a pdf",
    "make a powerpoint on the receivables audit",
    "prepare a word memo on prepaid expenses",
    "give pdf of TR ageing",
    "make ppt of debtors analysis",
    "prepare a word report on inventory findings",
    "export the creditors analysis to pdf",
    "TR ageing in word",
    "prepaid working pdf me de do",
    "summarise the receivables findings in a word document",
    "make slides on the fixed asset audit",
    "prepare a pdf report of the prepaid schedule",
    "convert the debtors workpaper into pdf",
    "give me a word file of the payroll checks",
])

# --------------------------------------------------------------------------- templated variety across FS areas

AREAS = ["trade receivables", "debtors", "prepaid expenses", "creditors", "inventory", "fixed assets", "loans",
         "salaries", "revenue", "other expenses", "GST payable", "TDS", "provisions", "investments", "cash",
         "security deposits", "advances"]
WORK_TEMPLATES = ["prepare workpaper for {a}", "{a} workpaper", "check {a} and find errors", "{a} ka working bana do",
                  "analyse {a}", "audit {a}"]
QUESTION_TEMPLATES = ["what is the total of {a}?", "how much is {a} as per the file"]


def templated() -> list[Case]:
    out: list[Case] = []
    for area in AREAS:
        out += [Case(t.format(a=area), "workpaper", False, "template") for t in WORK_TEMPLATES]
        out += [Case(t.format(a=area), "chat", False, "template_q") for t in QUESTION_TEMPLATES]
    return out


ALL: list[Case] = (WORK_PLAIN + WORK_TYPO + WORK_HINGLISH + WORK_NOVERB + WORK_MULTI + WORK_FOLLOWUP + BANK + CHAT
                   + CHAT_TRICKY + DIRECT + DIRECT_AFTER + REPORT + templated())

if __name__ == "__main__":
    from collections import Counter
    print(len(ALL), Counter(c.route for c in ALL), Counter(c.tag for c in ALL))
