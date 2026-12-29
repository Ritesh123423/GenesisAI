"""What may stand under "Cash and cash equivalents", and what may not without the user's word.

A cash credit, an overdraft, a loan or any account with a balance below nil is money the bank has lent. Ind AS 7 lets a bank overdraft
into cash and cash equivalents only when it is repayable on demand and forms part of how the entity manages its cash. No file says that,
so such an account is put under borrowings and the user is asked.
"""
from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

from audit_agent.genesis import wording

BORROWINGS = "Borrowings"
_LENT = {"overdraft": "an overdraft", "overdrafts": "an overdraft", "od": "an overdraft", "occ": "a cash credit account", "cc": "a cash credit account", "wcdl": "a loan", "loan": "a loan", "loans": "a loan",
         "ओवरड्राफ्ट": "an overdraft", "ऋण": "a loan", "लोन": "a loan", "कर्ज": "a loan"}
_PAIRS = {("cash", "credit"): "a cash credit account", ("o", "d"): "an overdraft", ("c", "c"): "a cash credit account", ("over", "draft"): "an overdraft", ("packing", "credit"): "a loan",
          ("कैश", "क्रेडिट"): "a cash credit account", ("नकद", "ऋण"): "a cash credit account"}
_BALANCE = frozenset("balance balances amount outstanding book books ledger statement closing gl tb शेष बैलेंस राशि".split())
_NO_BALANCE = frozenset("difference differences diff variance farak limit limits sanctioned adjustment adjustments unreconciled opening change movement interest charges rate अंतर फर्क".split())


def is_cash(value: Any) -> bool:
    words = [w for w in wording.split(value) if w != "and"][:3] if isinstance(value, str) else []
    return words[:2] == ["cash", "cash"] and words[2:] in (["equivalent"], ["equivalents"])


def is_balance(heading: str) -> bool:
    words = set(wording.split(heading))
    return bool(words & _BALANCE) and not words & _NO_BALANCE


def why_not(texts: Iterable[Any], balances: Iterable[Any]) -> str:
    """Why an account is no cash and cash equivalent by itself; empty when nothing speaks against it."""
    named = ""
    for text in texts:
        words = wording.split(text) if isinstance(text, str) else []
        named = named or next((_LENT[w] for w in words if w in _LENT), "") or next((_PAIRS[p] for p in zip(words, words[1:]) if p in _PAIRS), "")
    below = next((float(v) for v in balances if isinstance(v, (int, float)) and not isinstance(v, bool) and not math.isnan(v) and v < 0), None)
    if below is None:
        return f"is {named}" if named else ""
    return (f"is {named} with a negative balance" if named else "has a negative balance") + f" ({below:,.2f})"


def _asked(names: Sequence[tuple[str, str]], column: str) -> str:
    told = "; ".join(f"{name} {why}" for name, why in names[:6]) + (f"; and {len(names) - 6} more" if len(names) > 6 else "")
    return (f"{told}, so “{column}” says {BORROWINGS}. Ind AS 7 lets a bank overdraft into cash and cash equivalents only if it is repayable on demand and forms part of the company's cash management. "
            "Is that so here? If yes, tell me and I will move it.")


def put_right(made: Any) -> None:
    """The class of each account of a finished table (runner.Made). An account that is money lent goes under borrowings and the user is
    asked. Where a row adds several accounts up, it cannot be moved by itself: then it is a fault."""
    table, f = made.table, made.main
    if table is None or not len(table):
        return
    for c in made.sheet.columns:
        if c.name not in table or not any(is_cash(v) for v in table[c.name]):
            continue
        moved: list[tuple[str, str]] = []
        for n in range(len(table)):
            if not is_cash(table[c.name].iloc[n]):
                continue
            behind = made.rows.of[n] if f is not None and n < len(made.rows.of) else []
            own = {k: table[k].iloc[n] for k in table.columns if k != c.name and not str(k).startswith("_")}
            if len(behind) > 1:
                lent = [r for r in behind if why_not((f.df[k].iloc[r] for k, kind in f.kinds.items() if kind != "number"), (f.df[k].iloc[r] for k, kind in f.kinds.items() if kind == "number" and is_balance(k)))]
                if lent:
                    made.faults.append(f"the row “{table[c.name].iloc[n]}” adds up {len(lent)} accounts that are a cash credit, an overdraft, a loan or below nil (row {', '.join(str(int(f.df['_row'].iloc[r])) for r in lent[:6])} of the file). "
                                       f"They belong under '{BORROWINGS}'")
                continue
            texts, balances = [v for v in own.values() if isinstance(v, str)], [v for k, v in own.items() if is_balance(k)]
            if behind:
                texts += [f.df[k].iloc[behind[0]] for k, kind in f.kinds.items() if kind != "number"]
                balances += [f.df[k].iloc[behind[0]] for k, kind in f.kinds.items() if kind == "number" and is_balance(k)]
            why = why_not(texts, balances)
            if why:
                borrowed = next((v for v in table[c.name] if isinstance(v, str) and v.casefold().startswith("borrowing")), BORROWINGS)
                table.at[table.index[n], c.name] = borrowed
                moved.append((next((v[:60] for v in own.values() if isinstance(v, str) and v.strip()), f"row {n + 1}"), why))
                made.settled.add((c.name, n))
        if moved:
            made.notes.append(_asked(moved, c.name))


def question(made: Sequence[Any]) -> Any:
    """The open question on one account that was moved, so that a plain "yes" puts it back; None when there is none or more than one."""
    from audit_agent.workpapers.corrections import Figure, Unclear
    moved = [(one, column, n) for one in made for column, n in sorted(one.settled)]
    if len(moved) != 1:
        return None
    one, column, n = moved[0]
    row = one.table.iloc[n]
    name = next((str(row[c.name]) for c in one.sheet.columns if c.name != column and isinstance(row[c.name], str) and row[c.name].strip()), "")
    if not name:
        return None
    put = next((v for v in one.table[column] if is_cash(v)), "Cash and cash equivalents")
    return Unclear(f"{name}: {column}", f"Is {name} repayable on demand and part of the company's cash management?", ["Yes", "No"],
                   held=Figure(f"{name}: {column} is {put}", None, clues=[w for w in wording.split(name) if len(w) > 1], heading=column, text=str(put)), choices=[{}, None])


def in_workbook(book: Any, sums: Any, own_sheets: Any) -> list[str]:
    """Accounts that stand under cash and cash equivalents in a finished workbook, whatever made it, although they are money lent.
    What the user has decided stands in the revision log and is left alone."""
    from audit_agent.workpapers import pack
    decided = " ".join(str(v) for line in pack.read_log(book) if any(is_cash(v) for v in line) for v in line if v)
    out = []
    for ws in book.worksheets:
        if own_sheets.match(ws.title) or ws.max_row * ws.max_column > 60_000:
            continue
        rows = list(ws.iter_rows())
        for n, row in enumerate(rows):
            at = next((c for c in row if is_cash(c.value) and any(isinstance(x.value, str) and x.value.strip() and not x.value.startswith("=") for x in row if x.column < c.column)), None)
            if at is None:
                continue
            headings = next((r for r in reversed(rows[:n]) if isinstance(r[at.column - row[0].column].value, str) and sum(isinstance(c.value, str) for c in r) >= max(2, sum(c.value is not None for c in r) - 1)
                             and not is_cash(r[at.column - row[0].column].value)), None)
            if headings is None:
                continue
            balances = [sums.safe(ws.title, c.coordinate) for c, h in zip(row, headings) if isinstance(h.value, str) and is_balance(h.value)]
            texts = [c.value for c in row if c is not at and isinstance(c.value, str) and not c.value.startswith("=")]
            why = why_not(texts, balances)
            if why and not (texts and texts[0] in decided or f"{at.coordinate}" in decided.split()):
                out.append(f"{texts[0][:60]} stands under “{at.value}” in {ws.title}!{at.coordinate}, but it {why}. It belongs under borrowings, unless you tell me it is repayable on demand and part of the company's cash management")
    return out
