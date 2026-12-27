"""What a program written for one step of an assignment may use (copied into the sandbox, where the program runs).

The client's tables are ready as pandas DataFrames under the names the evidence map gives them. A program reports through
the functions below; nothing it prints or returns any other way counts.
"""

from __future__ import annotations

import json
import pickle
import re
from pathlib import Path

import numpy as np
import pandas as pd

_OUT = {"answers": [], "each": [], "flags": [], "schedules": [], "limitations": [], "tested": []}
TABLES = pickle.loads(Path("tables.pickle").read_bytes()) if Path("tables.pickle").exists() else {}
EARLIER = pickle.loads(Path("earlier.pickle").read_bytes()) if Path("earlier.pickle").exists() else {}


def _plain(v):
    if v is None or v is pd.NaT or (isinstance(v, float) and v != v):
        return None
    if isinstance(v, (pd.Timestamp, np.datetime64)):
        return pd.Timestamp(v).strftime("%Y-%m-%d")
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10]
    if isinstance(v, (bool, np.bool_)):
        return bool(v)
    if isinstance(v, np.generic):
        return v.item()
    return v if isinstance(v, (int, float, str)) else str(v)


def _save():
    Path("output").mkdir(exist_ok=True)
    Path("output/result.json").write_text(json.dumps(_OUT, default=str), encoding="utf-8")


def idkey(value):
    """One form of an identifier or name, whatever its case, spaces or punctuation. Works on a value or a column."""
    if isinstance(value, pd.Series):
        return value.map(idkey)
    if value is None or (isinstance(value, float) and value != value):
        return ""
    return re.sub(r"[^0-9a-z]+", "", re.sub(r"\.0$", "", str(value).strip()).casefold())


class Confirmed(dict):
    """The figures already confirmed, by name. A name written a little differently still finds its figure."""

    def __missing__(self, name):
        for k in self:
            if idkey(k) == idkey(name):
                return self[k]
        raise KeyError(f"{name} is not confirmed. Confirmed are: {', '.join(self) or 'none'}")


def items_in(cell, sep=";"):
    """The items of a cell that holds a list: "Create PO; Receive Goods" -> {"Create PO", "Receive Goods"}."""
    return {x.strip() for x in str(cell).split(sep) if x.strip()} if isinstance(cell, str) else set()


def differs(a, b):
    """True where two amounts differ by more than rounding, or two texts are not the same but for case and punctuation.
    Works on values and on whole columns."""
    if isinstance(a, pd.Series) or isinstance(b, pd.Series):
        index = a.index if isinstance(a, pd.Series) else b.index
        left = a if isinstance(a, pd.Series) else pd.Series([a] * len(index), index=index)
        right = b if isinstance(b, pd.Series) else pd.Series([b] * len(index), index=index)
        return pd.Series([bool(differs(x, y)) for x, y in zip(left, right)], index=index)
    blank = [x is None or x is pd.NaT or (isinstance(x, float) and x != x) for x in (a, b)]
    if any(blank):
        return not all(blank)
    number = lambda x: isinstance(x, (int, float, np.integer, np.floating)) and not isinstance(x, (bool, np.bool_))
    if number(a) and number(b):
        return abs(a - b) > max(0.011, min(1.0, 0.0005 * max(abs(a), abs(b))))
    if isinstance(a, str) and isinstance(b, str):
        return idkey(a) != idkey(b)
    return a != b


def same(a, b):
    found = differs(a, b)
    return ~found if isinstance(found, pd.Series) else not found


def above(a, b):
    """a > b by more than rounding."""
    return (a > b) & differs(a, b)


def below(a, b):
    return (a < b) & differs(a, b)


def by_slab(amount, *slabs):
    """An amount at rates that change by slab, each part at its own rate: by_slab(x, (0, 200, 0.08), (200, 350, 0.10), (350, None, 0.12)).
    Each slab is (from, to, rate); None is no upper limit. Works on one amount and on a whole column."""
    if len(slabs) == 1 and isinstance(slabs[0], (list, tuple)) and slabs[0] and isinstance(slabs[0][0], (list, tuple)):
        slabs = tuple(slabs[0])
    if not slabs or any(len(x) != 3 for x in slabs):
        raise ValueError("by_slab: give each slab as (from, to, rate), e.g. by_slab(x, (0, 200, 0.08), (200, None, 0.10))")
    for n, (low, high, rate) in enumerate(slabs):
        if n and low != slabs[n - 1][1]:
            raise ValueError(f"by_slab: slab {n + 1} starts at {low}, but the one before it ends at {slabs[n - 1][1]}. 'The next 150' after 200 is (200, 350, ...).")
        if high is not None and high <= low:
            raise ValueError(f"by_slab: slab {n + 1} ends at {high}, which is not above its start {low}")
        if not 0 <= rate < 1:
            raise ValueError(f"by_slab: the rate {rate} of slab {n + 1} must be a fraction, e.g. 0.08 for 8%")
    if isinstance(amount, pd.Series):
        return amount.map(lambda v: by_slab(v, *slabs))
    parts = [(low, high, rate, max(0.0, min(amount, high if high is not None else amount) - low)) for low, high, rate in slabs]
    schedule(pd.DataFrame([{"From": low, "To": high, "Rate %": round(rate * 100, 4), "Amount in slab": part, "At this rate": round(part * rate, 2)}
                           for low, high, rate, part in parts]), "Rates by slab")
    return sum(part * rate for _, _, rate, part in parts)


def records(df):
    """The rows one by one, as dictionaries; a blank is None."""
    for r in df.to_dict("records"):
        yield {k: _plain_blank(v) for k, v in r.items()}


def _plain_blank(v):
    return None if v is None or v is pd.NaT or (isinstance(v, float) and v != v) else v


def _linked(rows, unlinked):
    """True where the records of the other tables a test relies on are there."""
    there = pd.Series(True, index=rows.index)
    for c in unlinked:
        there &= rows[c].map(lambda v: v is not False and v is not np.False_ and bool(v)).astype(bool)
    return there


def _finish_columns(rows, bad, why, amount, item, unlinked=()):
    """The end of a test written over whole columns: ``bad`` is True/False for every row."""
    def truth(x, name):
        if isinstance(x, (bool, np.bool_)):
            return pd.Series(bool(x), index=rows.index)
        if isinstance(x, np.ndarray) and len(x) == len(rows):
            x = pd.Series(x, index=rows.index)
        if not isinstance(x, pd.Series):
            raise TypeError(f"{name} must be a True/False column over rows, not {type(x).__name__}")
        x = x.reindex(rows.index)
        if x.dropna().map(lambda v: isinstance(v, (bool, np.bool_))).all():
            return x.map(lambda v: bool(v) if isinstance(v, (bool, np.bool_)) else False).astype(bool)
        raise TypeError(f"{name} must hold True or False; it holds {x.dropna().iloc[0]!r}")
    there = _linked(rows, unlinked)
    tested(int(there.sum()))
    bad = rows[truth(bad, "bad") & there].copy()
    if len(bad):
        bad["_why"] = why.reindex(bad.index) if isinstance(why, pd.Series) else str(why)
        if isinstance(amount, np.ndarray) and len(amount) == len(rows):
            amount = pd.Series(amount, index=rows.index)
        if isinstance(amount, (int, float, np.integer, np.floating)) and len(bad) > 1:
            amount = None  # one total for all rows says nothing about a single row
        if amount is not None:
            bad["_amount"] = amount.reindex(bad.index) if isinstance(amount, pd.Series) else amount
        flag(bad, item=item, why="_why", amount="_amount" if amount is not None else None)


class _Row(dict):
    def __missing__(self, key):
        raise KeyError(f"{key!r}. The row has: {[k for k in self if k != '_row']}")


def _finish_check(rows, check, item, unlinked=()):
    """The end of a test written for one row: check(row) gives None, or the reason the row fails."""
    count, bad = 0, []
    for r in records(rows[_linked(rows, unlinked)]):
        try:
            found = check(_Row(r))
        except KeyError:
            raise
        except Exception as exc:
            blanks = [k for k, v in r.items() if v is None]
            raise type(exc)(f"{exc} -- in the row where {item} is {r.get(item)!r}; blank (None) in that row: {blanks}") from None
        said = found.strip().rstrip(".").casefold() if isinstance(found, str) else found
        if found is False or said in ("does not apply", "not applicable"):
            continue
        count += 1
        if found and said not in ("in order", "ok", "allowed", "compliant"):
            bad.append({**r, "_why": found if isinstance(found, str) else "the condition is not met"})
    tested(count)
    if bad:
        flag(pd.DataFrame(bad), item=item, why="_why")


def _note(name, value, how):
    """One amount a program worked out, as it is worked out: the calculation, line by line, whatever the variable holds later."""
    if not isinstance(value, (int, float, np.integer, np.floating)) or isinstance(value, (bool, np.bool_)) or value != value or how in ("0", "0.0"):
        return
    table = next((x for x in _OUT["schedules"] if x["title"] == "Calculation"), None)
    if table is None:
        table = {"title": "Calculation", "columns": ["Step", "How", "Amount"], "count": 0, "rows": []}
        _OUT["schedules"].insert(0, table)
    name = name.replace("_", " ").strip().capitalize()
    if len(table["rows"]) < 60 and [name, float(value)] not in [[r[0], r[2]] for r in table["rows"]]:
        table["rows"].append([name, how, float(value)])
        table["count"] = len(table["rows"])
        _save()


def answer(label, value, unit=""):
    """Report a figure that answers the question."""
    if isinstance(value, str) and not isinstance(label, str):
        label, value = value, label
    if isinstance(value, pd.Series):
        if len(value) != 1:
            raise TypeError(f'answer("{label}", ...) needs one number, not a column of {len(value)}. Use .sum() or similar.')
        value = value.iloc[0]
    value = _plain(value)
    if value is None:
        raise ValueError(f'answer("{label}", ...) got an empty value (NaN). A lookup or a join did not find its match.')
    _OUT["answers"].append({"label": str(label), "value": value, "unit": str(unit)})
    print(f"ANSWER {label}: {value:,.2f} {unit}" if isinstance(value, (int, float)) else f"ANSWER {label}: {value}")
    _save()


def answer_each(rows, item, amount, label):
    """Report one figure for each party, branch, asset ... : ``item`` names the column that says whose it is, ``amount`` the
    column with the figure. Several rows of one item are added up."""
    if isinstance(rows, pd.Series):
        rows = rows.rename(amount if isinstance(amount, str) else "Amount").reset_index()
        rows.columns = [item, amount]
    if isinstance(rows, dict):
        rows = pd.DataFrame(list(rows.items()), columns=[item, amount])
    if item not in rows.columns and rows.index.name == item:
        rows = rows.reset_index()
    for c in (item, amount):
        if c not in rows.columns:
            raise KeyError(f"answer_each: {c!r} is not a column of these rows. Columns: {list(rows.columns)}")
    if rows[amount].isna().any():
        raise ValueError(f"answer_each: {amount!r} is empty for {', '.join(map(str, rows[rows[amount].isna()][item].head(5)))}")
    for name, value in rows.groupby(item, sort=False)[amount].sum().items():
        _OUT["each"].append({"label": str(label), "item": str(_plain(name)), "value": float(value)})
    print(f"ANSWER {label}: {rows[item].nunique()} items, {float(rows[amount].sum()):,.2f} in all")
    _save()


def flag(rows, item, why, amount=None):
    """Raise every row of a filtered DataFrame as an exception. ``item`` is the column that names it (its number, code or
    name); ``why`` is the reason, as text or as a column name; ``amount`` is an optional column with the money at stake."""
    if isinstance(rows, dict):
        rows = pd.DataFrame([rows])
    if isinstance(rows, pd.Series):
        rows = rows.to_frame().T
    if not isinstance(rows, pd.DataFrame):
        raise TypeError("flag(rows, ...) needs the DataFrame of the rows that fail, e.g. flag(df[df['x'] > 5], item='No', why='...')")
    if item not in rows.columns:
        raise KeyError(f"flag: item={item!r} is not a column of these rows. Columns: {list(rows.columns)}")
    if amount is not None and amount not in rows.columns:
        raise KeyError(f"flag: amount={amount!r} is not a column of these rows. Columns: {list(rows.columns)}")
    for _, r in rows.iterrows():
        reason = r[why] if why in rows.columns else why
        record = {str(k): _plain(v) for k, v in r.items() if k not in ("_why", "_amount")}
        money = _plain(r[amount]) if amount is not None else None
        _OUT["flags"].append({"item": str(_plain(r[item])), "why": str(reason), "amount": money if isinstance(money, (int, float)) else None,
                              "record": record})
    print(f"FLAGGED {len(rows)}: {', '.join(str(_plain(v)) for v in rows[item].head(15))} -- {why}")
    _save()


def tested(rows):
    """Say which rows were tested (the population), so the work can state how many were looked at."""
    _OUT["tested"].append(int(rows) if isinstance(rows, (int, np.integer)) else int(len(rows)))
    print(f"TESTED {_OUT['tested'][-1]} rows")
    _save()


def schedule(rows=None, title="Working", *more, **ignored):
    """Keep a table for the working paper (at most 500 rows are kept). A table that cannot be kept never costs the result."""
    try:
        if rows is not None and not (isinstance(rows, str) and isinstance(title, str)):
            _keep_table(rows, title)
    except Exception as exc:
        print(f"SCHEDULE left out ({type(exc).__name__}: {exc})"[:200])


def _keep_table(rows, title):
    if isinstance(rows, str) and not isinstance(title, str):
        rows, title = title, rows  # given the other way round
    if isinstance(rows, (int, float, np.integer, np.floating)):
        return answer(title, rows)  # one number is a figure, not a table
    if isinstance(rows, dict) and not any(isinstance(v, (list, tuple, pd.Series)) for v in rows.values()):
        rows = pd.DataFrame(list(rows.items()), columns=["Item", "Amount"])
    if isinstance(rows, pd.Series):
        rows = rows.reset_index()
    if not isinstance(rows, pd.DataFrame):
        rows = pd.DataFrame(rows)
    if not isinstance(rows.index, pd.RangeIndex) and rows.index.name and rows.index.name not in rows.columns:
        rows = rows.reset_index()
    rows = rows.copy()
    rows.columns = [" ".join(map(str, c)).strip() if isinstance(c, tuple) else str(c) for c in rows.columns]
    _OUT["schedules"].append({"title": str(title), "columns": list(rows.columns), "count": len(rows),
                              "rows": [[_plain(v) for v in r] for r in rows.head(500).itertuples(index=False, name=None)]})
    print(f"SCHEDULE {title}: {len(rows)} rows")
    print(rows.head(4).to_string(max_colwidth=28)[:700])
    _save()


def limitation(text):
    """Say what could not be done because something is not in the files."""
    _OUT["limitations"].append(str(text))
    print(f"LIMITATION {text}")
    _save()


def earlier(step):
    """The first schedule an earlier step made, as a DataFrame."""
    if step not in EARLIER:
        raise KeyError(f"No earlier step {step!r} with a schedule. There are: {list(EARLIER)}")
    return EARLIER[step].copy()


globals().update({name: df.copy() for name, df in TABLES.items()})
if __name__ == "desk":   # beside a program in the sandbox; the engine itself only looks the functions up
    _save()
__all__ = ["Confirmed", "by_slab", "_note", "_finish_columns", "_finish_check", "differs", "same", "above", "below", "records", "pd", "np", "idkey", "items_in", "answer", "answer_each", "flag", "tested", "schedule", "limitation", "earlier", *TABLES]
