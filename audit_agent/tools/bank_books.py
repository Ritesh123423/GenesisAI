"""Getting a bank statement and the books ready for the matching engine, however the client's files are laid out.

* ``read_any_layout``: rows under a heading that is not on the first line, or that is written over two lines.
* ``prepare``: columns under names the engine cannot mistake (one "Withdrawal Amount (INR)" is not the net amount), and
  opening and closing balances kept as balances, not as payments.
* ``bank_account_only``: a general ledger holds every account; only the bank's own account is compared with the statement.
* ``open_items`` and ``proof``: every item that does not match, in words, and whether together they explain the difference.

Nothing here decides what matches: that stays with ``analyzer.multi_pass_reconcile``.
"""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Callable

from audit_agent.tools.cleaner import iso_date, month_first, month_first_iso, parse_currency_or_number
from audit_agent.workpapers import readers

SHEET_TYPES = {".xlsx", ".xlsm", ".xls", ".xlsb", ".csv", ".tsv"}
_OUT = re.compile(r"\b(?:debits?|dr|withdrawals?|withdrawn|payments?|paid(?:\s+out)?|outflows?|money\s+out)\b", re.I)
_IN = re.compile(r"\b(?:credits?|cr|deposits?|deposited|receipts?|received|paid\s+in|inflows?|money\s+in)\b", re.I)
_NOT_MONEY = re.compile(r"\b(?:date|dt|no|number|ref|type|mode|by|to|name|balance|voucher|indicator|slip)\b", re.I)
_BALANCE_ROW = re.compile(r"^\W*(?:(?:opening|closing)\b.{0,20}\bbal(?:ance|\.)?|bal(?:ance)?\.?\s*(?:b/?f|c/?f|brought|carried)\b.*|(?:brought|carried)\s+forward|b/?f|c/?f)\W*$", re.I)
_BANK_WORDS = re.compile(r"\bbank\b|\bcurrent\s+a/?c\b|\bc/?a\s+(?:a/c|no)\b|\b(?:cc|od|ca|sb)\s+a/?c\b|\bcash\s+credit\b|\boverdraft\b", re.I)
_ACCOUNT_COLUMN = re.compile(r"^\W*(?:(?:a/?c|account|ledger|gl|g/l)(?:\s+(?:a/?c|account|ledger|head))?(?:\s*(?:name|title|description|head))?|account\s+head|head\s+of\s+account)\W*$", re.I)
_VOUCHER_COLUMN = re.compile(r"\b(?:voucher|vch|vr|journal|document|doc|entry|jv)\b.*\b(?:no|number|id|#)|^\W*(?:voucher|vch)\W*$", re.I)


def _plain(name: Any) -> str:
    return re.sub(r"[^a-z0-9/]+", " ", str(name).casefold()).strip()


# ------------------------------------------------------------------------------------------ reading

def _grids(path: Path, sheet_name: str | None = None) -> list[tuple[str, list[list[Any]]]]:
    if path.suffix.lower() in (".csv", ".tsv"):
        return [(path.stem, readers._csv_grid(path))]
    from audit_agent.tools import office_file
    out = []
    for sheet in office_file.book(path, data_only=True):
        if sheet.sheet_state == "visible" and (not sheet_name or sheet.title == sheet_name):
            grid = readers._grid(sheet)
            readers._fill_merged(sheet, grid)
            out.append((sheet.title, grid))
    return out


def read_any_layout(path: str | Path, sheet_name: str | None = None, change: Callable[[list[list[Any]]], None] | None = None,
                    grids: list[tuple[str, list[list[Any]]]] | None = None) -> dict[str, Any] | None:
    """The listing in a file, whichever line its headings are on; of several, the one with dates and amounts, then the longest.
    ``change`` may put figures right in the rows before they are read. ``grids``: the sheets, when they are at hand already: a large workbook takes seconds to open."""
    path = Path(path)
    if path.suffix.lower() not in SHEET_TYPES:
        return None
    best: tuple[tuple[bool, int], readers.Table] | None = None
    for name, grid in _grids(path, sheet_name) if grids is None else grids:
        if change is not None:
            change(grid)
        table = readers.read_sheet(name, grid, path.name)
        if not isinstance(table, readers.Table) or not table.records:
            continue
        dated = any(sum(readers.is_date(r[c]) for r in table.records) >= 0.5 * len(table.records) for c in table.columns)
        money = any(table.added_up(c) for c in table.columns)
        rank = (dated and money, len(table.records))
        if best is None or rank > best[0]:
            best = (rank, table)
    if best is None:
        return None
    table = best[1]
    records = [{**{c: r[c] for c in table.columns}, "__source_row__": r["_row"]} for r in table.records]
    return {"columns": list(table.columns), "records": records, "sheet_name": table.name, "header_row": table.header_rows[0],
            "notes": list(table.notes)}


def heading_text(path: str | Path) -> str:
    """The lines above and around the headings of a file: the bank's name, the account's name and number."""
    try:
        grids = _grids(Path(path))
    except Exception:
        return ""
    return " ".join(str(v) for _, grid in grids for row in grid[:12] for v in row if isinstance(v, str))


_BOOK_TITLE = re.compile(r"\b(?:cash|bank|day)\s*books?\b|\bledgers?\b|\bbooks?\s+of\s+account\b|\b(?:receipts?\s+and\s+payments?)\b", re.I)
_STATEMENT_TITLE = re.compile(r"\b(?:e-?)?statement\b|\bstmt\b|\bpass\s*book\b|\baccount\s+(?:activity|summary)\b|\btransaction\s+(?:history|details)\b", re.I)


def side_named(text: str) -> str | None:
    """Which side of the reconciliation a file says it is, by its name or the lines above its headings; None when it says neither or both."""
    text = re.sub(r"[_\-.]+", " ", text)
    book, statement = bool(_BOOK_TITLE.search(text)), bool(_STATEMENT_TITLE.search(text))
    return None if book == statement else "book" if book else "bank_statement"


# ------------------------------------------------------------------------------------------ columns

def role_of(filename: str, records: list[dict[str, Any]]) -> str | None:
    """Which side of a bank reconciliation a file is, from its name first and then from its columns: "book", "bank_statement" or None."""
    name = re.sub(r"[^a-z0-9]+", " ", str(filename or "").casefold()).strip()
    columns = [re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_") for key in (records[0].keys() if records else [])]
    named = side_named(name)
    book_name = named == "book" or bool(re.search(r"\bbooks?\b", name)) and named is None
    statement_name = named == "bank_statement"
    book_score = (10 if book_name else 0) + sum(any(token in col for token in (
        "voucher", "payment_reference", "deposit_slip", "type_of_transaction", "amount_in_accounting_currency",
    )) for col in columns) * 2
    statement_score = (10 if statement_name else 0) + sum(any(token in col for token in (
        "withdrawal", "deposit", "balance", "description", "account_number",
    )) for col in columns) * 2
    if book_name and not statement_name:
        return "book"
    if statement_name and not book_name:
        return "bank_statement"
    if records and account_column(records):
        return "book"  # every account with its vouchers: the general ledger
    if book_score >= 4 and book_score > statement_score:
        return "book"
    if statement_score >= 4 and statement_score > book_score:
        return "bank_statement"
    return None


def fields_look_usable(records: list[dict[str, Any]]) -> bool:
    """Whether the entries have a date and an amount to match on."""
    columns = [re.sub(r"[^a-z0-9]+", "_", str(key).casefold()).strip("_") for key in (records[0] if records else {})]
    return any("date" in col for col in columns) and any(any(token in col for token in (
        "amount", "debit", "credit", "withdrawal", "deposit", "paid", "received", "receipt", "payment",
    )) for col in columns)


def _filled(records: list[dict[str, Any]], column: str) -> list[Any]:
    return [r.get(column) for r in records if r.get(column) not in (None, "")]


def _is_money(records: list[dict[str, Any]], column: str) -> bool:
    values = _filled(records, column)
    return bool(values) and sum(parse_currency_or_number(v) is not None for v in values) >= 0.8 * len(values)


def sides(records: list[dict[str, Any]]) -> tuple[str, str] | None:
    """The two amount columns (money out, money in) of a table that keeps them apart, e.g. Withdrawal / Deposit, Dr. / Cr."""
    names = [c for c in records[0] if not str(c).startswith("__")] if records else []
    out = [c for c in names if _OUT.search(_plain(c)) and not _IN.search(_plain(c)) and not _NOT_MONEY.search(_plain(c)) and _is_money(records, c)]
    into = [c for c in names if _IN.search(_plain(c)) and not _OUT.search(_plain(c)) and not _NOT_MONEY.search(_plain(c)) and _is_money(records, c)]
    return (out[0], into[0]) if len(out) == 1 and len(into) == 1 else None


_MARK = {**dict.fromkeys(("dr", "d", "debit", "debited", "withdrawal", "withdrawn", "w", "wdl", "payment", "paid", "out"), 0),
         **dict.fromkeys(("cr", "c", "credit", "credited", "deposit", "deposited", "dep", "receipt", "received", "in"), 1)}


def _mark(value: Any) -> int | None:
    return _MARK.get(re.sub(r"[^a-z]", "", str(value or "").casefold()))


def by_marker(records: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    """One amount column whose direction is said beside it (a Dr/Cr column) or behind the figure ("45,000.00 Dr"), written as two."""
    if not records or sides(records):
        return records
    names = [c for c in records[0] if not str(c).startswith("__")]
    amounts = [c for c in names if re.search(r"\b(?:amount|amt|value|inr|rs|npr)\b", _plain(c)) and not re.search(r"\bbal|date", _plain(c))]
    if len(amounts) != 1:
        return records
    column = amounts[0]
    filled = [r for r in records if r.get(column) not in (None, "")]
    if any((parse_currency_or_number(r[column]) or 0) < 0 for r in filled):
        return records  # the sign says it already
    beside = next((c for c in names if c != column and filled and all(_mark(r.get(c)) is not None for r in filled)
                   and {_mark(r.get(c)) for r in filled} <= {0, 1}), None)
    behind = re.compile(r"^(.*\d[\d,.\s]*)\s*\(?(dr|cr|d|c)\b\.?\)?\s*$", re.I)
    trailing = beside is None and bool(filled) and all(isinstance(r[column], str) and behind.match(r[column]) for r in filled)
    if beside is None and not trailing:
        return records
    pair = ("Debit", "Credit") if role == "book" else ("Withdrawal", "Deposit")
    out = []
    for r in records:
        figure, mark = r.get(column), _mark(r.get(beside)) if beside else None
        if trailing and isinstance(figure, str) and (m := behind.match(figure)):
            figure, mark = m.group(1).strip(), _mark(m.group(2))
        row = {k: v for k, v in r.items() if k not in (column, beside)}
        row[pair[0]], row[pair[1]] = (figure if mark == 0 else None), (figure if mark == 1 else None)
        out.append(row)
    return out


def prepare(records: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    """The same rows with the columns the engine looks for under names it cannot mistake. Nothing is changed when they already are."""
    if not records:
        return records
    records = by_marker(records, role)
    names = [c for c in records[0] if not str(c).startswith("__")]
    rename: dict[str, str] = {}
    taken = {str(c).casefold() for c in names}

    def give(column: str, name: str) -> None:
        if column not in rename and (name.casefold() not in taken or str(column).casefold() == name.casefold()):
            rename[column] = name
            taken.add(name.casefold())

    pair = sides(records)
    if pair:
        out, into = pair
        plain_out, plain_in = _plain(out), _plain(into)
        cash_words = re.search(r"receipt|received|deposit|money\s+in|inflow", plain_in) or re.search(r"payment|paid|withdraw|money\s+out|outflow", plain_out)
        if role == "book" and cash_words:
            give(into, "Debit")
            give(out, "Credit")           # money received is a debit to the bank in the books
        elif any("amount" in _plain(c) for c in names) or not re.search(r"debit|withdraw|payment|paid", plain_out) \
                or not re.search(r"credit|deposit|receipt|received", plain_in):
            give(out, "Debit" if role == "book" else "Withdrawal")
            give(into, "Credit" if role == "book" else "Deposit")
    if not any("date" in _plain(c) for c in names):
        dated = [c for c in names if (v := _filled(records, c)) and sum(bool(iso_date(x)) and parse_currency_or_number(x) is None for x in v) >= 0.6 * len(v)]
        if dated:
            give(dated[0], "Date")
    for c in names:
        if re.search(r"\b(?:chq|instrument|inst)\b", _plain(c)) and "cheque" not in _plain(c) and "date" not in _plain(c) and " dt" not in _plain(c):
            give(c, "Cheque No")
        elif _VOUCHER_COLUMN.search(_plain(c)) and "voucher" not in _plain(c) and re.search(r"\b(?:vch|vr)\b", _plain(c)):
            give(c, "Voucher No")
    american = [c for c in names if re.search(r"\b(?:date|dt)\b", _plain(c)) and month_first(_filled(records, c))]
    money = [rename.get(c, c) for c in (pair or ())]
    balance = next((rename.get(c, c) for p in (r"balance", r"^(?:closing|running)(?: bal)?$|\bbal\b") for c in names if re.search(p, _plain(c)) and _is_money(records, c)), None)
    out_rows = []
    for r in records:
        row = {rename.get(k, k): (month_first_iso(v) or v) if k in american else v for k, v in r.items()}
        texts = [str(v).strip() for k, v in row.items() if isinstance(v, str) and v.strip() and parse_currency_or_number(v) is None and not iso_date(v)]
        if money and any(_BALANCE_ROW.match(t) for t in texts):
            amount = sum(((parse_currency_or_number(row.get(c)) or 0) * sign for c, sign in zip(money, (1, -1) if "Debit" in money[0] or role == "book" else (-1, 1))), 0.0)
            if balance is None:
                balance = "Balance"
            if row.get(balance) in (None, "") and amount:
                row[balance] = round(amount, 2)
            for c in money:
                row[c] = None
        out_rows.append(row)
    if balance == "Balance" and "Balance" not in out_rows[0]:
        out_rows[0]["Balance"] = None
    return out_rows


_REFERENCE_COLUMN = re.compile(r"\b(?:ref|reference|cheque|chq|utr|instrument|transaction|txn|payment|receipt)\b.*\b(?:no|number|id)\b|"
                               r"\b(?:ref|reference|cheque|chq|utr|instrument)\b", re.I)


def shared_reference(book: list[dict[str, Any]], statement: list[dict[str, Any]]) -> tuple[str, str] | None:
    """The reference column of each side that carries the same numbers (the cheque number, not the books' own voucher number)."""
    def held(records: list[dict[str, Any]]) -> dict[str, set[str]]:
        found = {}
        for c in records[0] if records else {}:
            if _REFERENCE_COLUMN.search(_plain(c)) and not re.search(r"\b(?:date|dt|amount|type|mode)\b", _plain(c)):
                found[c] = {k for v in _filled(records, c) if len(k := re.sub(r"[^a-z0-9]", "", re.sub(r"\.0$", "", str(v)).casefold())) >= 3}
        return found
    left, right = held(book), held(statement)
    best = max(((len(a & b), x, y) for x, a in left.items() for y, b in right.items()), default=(0, "", ""), key=lambda t: t[0])
    return (best[1], best[2]) if best[0] >= 2 else None


# ------------------------------------------------------------------------------------------ one account of a general ledger

def account_column(records: list[dict[str, Any]]) -> str | None:
    """The column naming the account each entry belongs to, when the table is a book of many accounts (its vouchers balance)."""
    if not records:
        return None
    pair = sides(records)
    column = next((c for c in records[0] if _ACCOUNT_COLUMN.match(str(c)) and len({_plain(v) for v in _filled(records, c)}) >= 2), None)
    if not pair or not column:
        return None
    voucher = next((c for c in records[0] if _VOUCHER_COLUMN.search(_plain(c))), None)
    groups: dict[str, list[float]] = defaultdict(list)
    for r in records:
        if voucher is None or r.get(voucher) not in (None, ""):
            groups[str(r.get(voucher)) if voucher else "all"].append((parse_currency_or_number(r.get(pair[0])) or 0) - (parse_currency_or_number(r.get(pair[1])) or 0))
    balanced = [abs(sum(v)) < 0.05 and len(v) > 1 for v in groups.values()]
    return column if balanced and sum(balanced) >= 0.8 * len(balanced) else None


def bank_account_only(records: list[dict[str, Any]], statement_text: str) -> tuple[list[dict[str, Any]], str, list[str]]:
    """The entries of the bank account the statement belongs to. Returns (entries, the account's name, accounts to choose from)."""
    column = account_column(records)
    if not column:
        return records, "", []
    names: dict[str, str] = {}
    for r in records:
        if r.get(column) not in (None, ""):
            names.setdefault(_plain(r[column]), " ".join(str(r[column]).split()))
    banks = {k: v for k, v in names.items() if _BANK_WORDS.search(v)}
    if len(banks) > 1:
        about = set(_plain(statement_text).split())
        digits = set(re.findall(r"\d{4,}", statement_text))

        def fit(name: str) -> float:
            words = [w for w in _plain(name).split() if len(w) > 2 and w not in {"bank", "account", "ltd", "limited", "the"}]
            number = any(d.endswith(x) or x.endswith(d) for d in digits for x in re.findall(r"\d{4,}", name))
            return 10 * number + sum(w in about for w in words) / max(1, len(words))
        ranked = sorted(banks, key=lambda k: -fit(banks[k]))
        if fit(banks[ranked[0]]) > fit(banks[ranked[1]]):
            banks = {ranked[0]: banks[ranked[0]]}
    if len(banks) != 1:
        return records, "", list((banks or names).values())[:8]
    key, name = next(iter(banks.items()))
    return [r for r in records if _plain(r.get(column) or "") == key], name, []


# ------------------------------------------------------------------------------------------ the open items, in words

def _show(record: dict[str, Any], used: dict[str, Any]) -> str:
    date = iso_date(record.get(used["date"])) if used.get("date") else None
    ref = str(record.get(used["ref"]) or "").strip() if used.get("ref") else ""
    text = " ".join(str(record.get(used["narration"]) or "").split())[:80] if used.get("narration") else ""
    shown = f"{date[8:10]}-{date[5:7]}-{date[:4]}" if date else "no date"
    return ", ".join(x for x in (shown, text, f"ref {ref}" if ref and ref not in text else "") if x)


def _amount(record: dict[str, Any], used: dict[str, Any]) -> float:
    """Signed as money in (+) or out (−) of the bank, the engine's own way."""
    def value(column: Any) -> float:
        return parse_currency_or_number(record.get(column)) or 0.0 if column else 0.0
    if used.get("positive") or used.get("negative"):
        return round(value(used.get("positive")) - value(used.get("negative")), 2)
    return round(value(used.get("amount")), 2)


def _controls(data: dict[str, Any], side: str) -> tuple[float | None, float]:
    s = data.get("summary") or {}
    return s.get(f"{side}_opening_balance"), float(s.get(f"{side}_signed_total") or 0)


def undated(records: list[dict[str, Any]], used: dict[str, Any]) -> list[dict[str, Any]]:
    """Rows with an amount whose date cannot be read: the engine leaves them out, so they are said, not dropped in silence."""
    return [r for r in records if _amount(r, used) and not iso_date(r.get(used["date"]))] if used.get("date") else []


def open_items(data: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """Every item that does not match, by what it means in a bank reconciliation."""
    used = data.get("columns_used") or {}
    left, right = used.get("left") or {}, used.get("right") or {}
    out: dict[str, list[dict[str, Any]]] = {k: [] for k in ("cheques", "transit", "charges", "credits", "amounts")}
    for r in data.get("unmatched_left") or []:
        a = _amount(r, left)
        out["cheques" if a < 0 else "transit"].append({"text": _show(r, left), "amount": abs(a), "effect": -a, "book_row": r.get("__source_row__")})
    for r in data.get("unmatched_right") or []:
        a = _amount(r, right)
        out["charges" if a < 0 else "credits"].append({"text": _show(r, right), "amount": abs(a), "effect": a, "bank_row": r.get("__source_row__")})
    for m in data.get("amount_mismatches") or []:
        a, b = float(m.get("left_amount") or 0), float(m.get("right_amount") or 0)
        out["amounts"].append({"text": _show(m.get("left") or m.get("right") or {}, left), "book": abs(a), "bank": abs(b), "amount": abs(round(b - a, 2)),
                               "effect": round(b - a, 2), "swapped": sorted(f"{abs(a):.2f}") == sorted(f"{abs(b):.2f}"),
                               "book_row": (m.get("left") or {}).get("__source_row__"), "bank_row": (m.get("right") or {}).get("__source_row__")})
    return out


HEADINGS = {"cheques": "In the books, not yet paid by the bank (payments)", "transit": "In the books, not yet credited by the bank (receipts)",
            "charges": "On the bank statement, not in the books (money out)", "credits": "On the bank statement, not in the books (money in)",
            "amounts": "In both, with a different amount"}


def proof(data: dict[str, Any], items: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Balance per books, plus or minus every open item, against the balance per bank."""
    (book_open, book_moves), (bank_open, bank_moves) = _controls(data, "left"), _controls(data, "right")
    known = book_open is not None and bank_open is not None
    book = round((book_open or 0) + book_moves, 2) if known else book_moves
    bank = round((bank_open or 0) + bank_moves, 2) if known else bank_moves
    opening = round((bank_open or 0) - (book_open or 0), 2) if known else 0.0
    grouped = round(sum(-float(g.get("variance") or 0) for g in data.get("grouped_matches") or []), 2)
    explained = round(sum(i["effect"] for group in items.values() for i in group) + opening + grouped, 2)
    difference = round(bank - book, 2)
    return {"balances": known, "book": book, "bank": bank, "difference": difference, "opening_difference": opening,
            "explained": explained, "unexplained": round(difference - explained, 2)}


def describe(data: dict[str, Any], limit: int = 40) -> tuple[str, dict[str, Any]]:
    """The list of items that do not match and the proof, as text for the reply."""
    items = open_items(data)
    p = proof(data, items)
    count = sum(len(v) for v in items.values())
    lines = [f"**Items that do not match ({count})**" if count else "**Every item matches.**"]
    undated = sum(1 for side, rows in (("left", data.get("undated_left") or []), ("right", data.get("undated_right") or [])) for _ in rows)
    if undated:
        lines.append(f"{undated} row(s) with an amount but no readable date were left out of the matching.")
    for key, group in items.items():
        if not group:
            continue
        lines.append(f"\n{HEADINGS[key]}: {len(group)}" + (f", total {sum(i['amount'] for i in group):,.2f}" if key != "amounts" else ""))
        for i in group[:limit]:
            if key == "amounts":
                lines.append(f"- {i['text']}: {i['book']:,.2f} in the books, {i['bank']:,.2f} at the bank (difference {i['amount']:,.2f}"
                             + ("; the same digits in another order" if i["swapped"] else "") + ")")
            else:
                lines.append(f"- {i['text']}: {i['amount']:,.2f}")
        if len(group) > limit:
            lines.append(f"- and {len(group) - limit} more, all listed in the workpaper")
    what = "Balance" if p["balances"] else "Net movement"
    lines.append(f"\n**Proof:** {what} per bank {p['bank']:,.2f}, {what.lower()} per books {p['book']:,.2f}, difference {p['difference']:,.2f}. "
                 + ("The items above explain all of it." if abs(p["unexplained"]) < 0.01 else
                    f"The items above explain {p['explained']:,.2f}; {p['unexplained']:,.2f} is still unexplained."))
    if p["opening_difference"]:
        lines.append(f"The opening balances already differ by {p['opening_difference']:,.2f}, which is part of this difference.")
    return "\n".join(lines), p
