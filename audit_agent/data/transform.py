"""Typed, validated transformations. No generated code, shell or SQL is ever run.

A transformation is a list of steps ``{"op": name, "params": {...}}``. Each step
is checked against the columns it receives before anything runs, then applied
as a stream. The output is always a new derived dataset; inputs are untouched.
"""

from __future__ import annotations

import time
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation
from itertools import islice
from typing import Any, Callable, Iterable, Iterator, List, Optional, Tuple

from audit_agent.data.store import DatasetStore
from audit_agent.data.values import NUMERIC_KINDS, classify, encode_cell, is_blank, normalise_key, to_date, to_decimal

MAX_OUTPUT_ROWS = 1_000_000
MAX_PIVOT_COLUMNS = 50
MAX_GROUPS = 500_000
PREVIEW_ROWS = 100
LINEAGE_ROWS = 20

Row = Tuple[int, List[Any], Optional[str]]


class TransformError(ValueError):
    """A step that cannot run, described so the user can fix the request."""


def store_number(value: Decimal) -> Any:
    """Whole numbers as integers; others as floats when that is exact enough, else as exact text."""
    if value == value.to_integral_value() and abs(value) < 10 ** 15:
        return int(value)
    return float(value) if len(value.as_tuple().digits) <= 15 else str(value)


def _column(columns: list[str], name: Any, step: str) -> int:
    if not isinstance(name, str):
        raise TransformError(f"{step}: a column name is required.")
    if name in columns:
        return columns.index(name)
    folded = [c.casefold() for c in columns]
    if name.casefold() in folded:
        if folded.count(name.casefold()) > 1:
            raise TransformError(f"{step}: '{name}' matches more than one column; use the exact name.")
        return folded.index(name.casefold())
    raise TransformError(f"{step}: there is no column named '{name}'. Available columns: {', '.join(columns[:30])}.")


def _columns(columns: list[str], names: Any, step: str) -> list[int]:
    if not isinstance(names, list) or not names:
        raise TransformError(f"{step}: a list of column names is required.")
    return [_column(columns, n, step) for n in names]


# ----------------------------------------------------------------- conditions

OPERATORS = {"eq", "ne", "gt", "ge", "lt", "le", "in", "not_in", "contains", "starts_with", "ends_with",
             "between", "is_null", "not_null"}


def _comparable(raw: Any, target: Any) -> tuple[Any, Any, str]:
    """Bring a cell and a target to the same type: numbers, then dates, then case-folded text."""
    kind, parsed = classify(raw)
    tkind, tparsed = classify(target)
    if kind in NUMERIC_KINDS and tkind in NUMERIC_KINDS:
        return parsed, tparsed, "n"
    if kind == "date" and tkind == "date":
        return parsed, tparsed, "d"
    return str(raw).strip().casefold(), str(target).strip().casefold(), "t"


def evaluate_condition(raw: Any, operator: str, value: Any = None, values: list[Any] | None = None) -> bool:
    kind = classify(raw)[0]
    if operator == "is_null":
        return is_blank(raw)
    if operator == "not_null":
        return not is_blank(raw)
    if is_blank(raw) or kind == "empty" and operator not in {"in", "not_in", "eq", "ne"}:
        return False
    if operator in {"in", "not_in"}:
        hit = any(_equal(raw, v) for v in values or [])
        return hit if operator == "in" else not hit
    if operator == "between":
        low, high = (values or [None, None])[:2]
        a, lo, _ = _comparable(raw, low)
        b, hi, _ = _comparable(raw, high)
        try:
            return lo <= a <= hi and b is not None
        except TypeError:
            return False
    a, b, mode = _comparable(raw, value)
    try:
        return {"eq": lambda: a == b, "ne": lambda: a != b, "gt": lambda: a > b, "ge": lambda: a >= b,
                "lt": lambda: a < b, "le": lambda: a <= b,
                "contains": lambda: str(b) in str(a), "starts_with": lambda: str(a).startswith(str(b)),
                "ends_with": lambda: str(a).endswith(str(b))}[operator]()
    except TypeError:
        return False


def _equal(raw: Any, target: Any) -> bool:
    a, b, _ = _comparable(raw, target)
    return a == b


# ---------------------------------------------------------------- expressions

FUNCTIONS = {"year", "month", "quarter", "year_month", "abs", "round", "lower", "upper", "trim", "concat", "neg"}
ARITHMETIC = {"add", "sub", "mul", "div"}


def _compile_expression(expression: Any, columns: list[str], issues: list[str]) -> Callable[[list[Any]], Any]:
    if not isinstance(expression, dict):
        raise TransformError("derive: the expression must be an object.")
    if "col" in expression:
        index = _column(columns, expression["col"], "derive")
        return lambda row: row[index]
    if "const" in expression:
        constant = expression["const"]
        return lambda row: constant
    if expression.get("op") in ARITHMETIC:
        parts = [_compile_expression(arg, columns, issues) for arg in expression.get("args", [])]
        if len(parts) < 2:
            raise TransformError("derive: arithmetic needs at least two operands.")
        operator = expression["op"]

        def arithmetic(row: list[Any]) -> Any:
            total: Decimal | None = None
            for part in parts:
                number = to_decimal(part(row))
                if number is None:
                    issues.append("not_numeric")
                    return None
                if total is None:
                    total = number
                elif operator == "add":
                    total += number
                elif operator == "sub":
                    total -= number
                elif operator == "mul":
                    total *= number
                else:
                    if number == 0:
                        issues.append("division_by_zero")
                        return None
                    total /= number
            return None if total is None else total
        return arithmetic
    function = expression.get("fn")
    if function in FUNCTIONS:
        parts = [_compile_expression(arg, columns, issues) for arg in expression.get("args", [])]
        if not parts:
            raise TransformError(f"derive: {function} needs an argument.")

        def call(row: list[Any]) -> Any:
            first = parts[0](row)
            if function in {"year", "month", "quarter", "year_month"}:
                day = to_date(first)
                if day is None:
                    issues.append("not_a_date")
                    return None
                return {"year": day.year, "month": day.month, "quarter": f"Q{(day.month - 1) // 3 + 1}",
                        "year_month": day.strftime("%Y-%m")}[function]
            if function in {"abs", "neg", "round"}:
                number = to_decimal(first)
                if number is None:
                    issues.append("not_numeric")
                    return None
                if function == "round":
                    places = int(to_decimal(parts[1](row)) or 0) if len(parts) > 1 else 0
                    return number.quantize(Decimal(1).scaleb(-places))
                return abs(number) if function == "abs" else -number
            if function == "concat":
                return "".join("" if (v := p(row)) is None else str(v) for p in parts)
            text = "" if first is None else str(first)
            return {"lower": text.casefold(), "upper": text.upper(), "trim": " ".join(text.split())}[function]
        return call
    raise TransformError(f"derive: unsupported expression {expression!r}. Use col, const, add, sub, mul, div "
                         f"or a function from {sorted(FUNCTIONS)}.")


# --------------------------------------------------------------------- stages

class Stage:
    """One step compiled against its input columns."""

    def __init__(self, name: str, columns: list[str], apply: Callable[[Iterator[Row]], Iterator[Row]],
                 stats: dict[str, Any]) -> None:
        self.name, self.columns, self.apply, self.stats = name, columns, apply, stats


def _counted(rows: Iterator[Row], stats: dict[str, Any], key: str) -> Iterator[Row]:
    for row in rows:
        stats[key] = stats.get(key, 0) + 1
        yield row


def compile_step(step: dict[str, Any], columns: list[str], dataset_id: str) -> Stage:
    op = step.get("op")
    params = step.get("params") or {}
    stats: dict[str, Any] = {"op": op, "rows_in": 0, "rows_out": 0, "cells_changed": 0, "columns_changed": [],
                             "warnings": []}

    def finish(new_columns: list[str], body: Callable[[Iterator[Row]], Iterator[Row]]) -> Stage:
        def apply(rows: Iterator[Row]) -> Iterator[Row]:
            return _counted(body(_counted(rows, stats, "rows_in")), stats, "rows_out")
        return Stage(str(op), new_columns, apply, stats)

    def mapping(function: Callable[[list[Any]], list[Any]], new_columns: list[str] | None = None) -> Stage:
        return finish(new_columns or columns, lambda rows: ((n, function(list(v)), s) for n, v, s in rows))

    if op == "select":
        keep = _columns(columns, params.get("columns"), "select")
        return mapping(lambda v: [v[i] for i in keep], [columns[i] for i in keep])
    if op == "rename":
        names = params.get("mapping")
        if not isinstance(names, dict) or not names:
            raise TransformError("rename: a mapping of old to new names is required.")
        new = list(columns)
        for old, replacement in names.items():
            new[_column(columns, old, "rename")] = str(replacement)
        if len({c.casefold() for c in new}) != len(new):
            raise TransformError("rename: the new names would make two columns share a name.")
        stats["columns_changed"] = list(names)
        return mapping(lambda v: v, new)
    if op == "filter":
        conditions = params.get("conditions")
        if not isinstance(conditions, list) or not conditions:
            raise TransformError("filter: at least one condition is required.")
        compiled = []
        for condition in conditions:
            operator = condition.get("operator")
            if operator not in OPERATORS:
                raise TransformError(f"filter: unsupported operator '{operator}'. Use one of {sorted(OPERATORS)}.")
            compiled.append((_column(columns, condition.get("column"), "filter"), operator,
                             condition.get("value"), condition.get("values")))
        logic = params.get("logic", "and")
        if logic not in {"and", "or"}:
            raise TransformError("filter: logic must be 'and' or 'or'.")
        combine = all if logic == "and" else any
        return finish(columns, lambda rows: ((n, v, s) for n, v, s in rows
                                             if combine(evaluate_condition(v[i], o, x, xs) for i, o, x, xs in compiled)))
    if op == "limit":
        count = params.get("n")
        if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= MAX_OUTPUT_ROWS:
            raise TransformError("limit: n must be a whole number from 1 upwards.")
        return finish(columns, lambda rows: islice(rows, count))
    if op == "sort":
        by = params.get("by")
        if not isinstance(by, list) or not by:
            raise TransformError("sort: a list of {column, direction} is required.")
        keys = [(_column(columns, b.get("column"), "sort"), b.get("direction", "asc") == "desc") for b in by]

        def sort_key(raw: Any) -> tuple[int, Any]:
            kind, parsed = classify(raw)
            if kind in NUMERIC_KINDS:
                return (0, parsed)
            if kind == "date":
                return (0, Decimal(parsed.toordinal()))
            return (1, str(raw).casefold()) if kind != "empty" else (2, "")

        def body(rows: Iterator[Row]) -> Iterator[Row]:
            items = list(rows)
            for index, descending in reversed(keys):
                items.sort(key=lambda row: sort_key(row[1][index]), reverse=descending)
            return iter(items)
        return finish(columns, body)
    if op == "derive":
        name = params.get("name")
        if not isinstance(name, str) or not name or name.casefold() in {c.casefold() for c in columns}:
            raise TransformError("derive: give the new column a name that is not already used.")
        issues: list[str] = []
        evaluate = _compile_expression(params.get("expression"), columns, issues)

        def derived(values: list[Any]) -> list[Any]:
            result = evaluate(values)
            return values + [store_number(result) if isinstance(result, Decimal) else encode_cell(result)]
        stage = mapping(derived, columns + [name])
        stats["columns_changed"] = [name]
        stats["issues"] = issues
        return stage
    if op in {"standardise_text", "trim_whitespace"}:
        targets = _columns(columns, params.get("columns"), op)
        case = params.get("case", "none")
        if case not in {"none", "lower", "upper", "title"}:
            raise TransformError("standardise_text: case must be none, lower, upper or title.")
        collapse = params.get("collapse_spaces", True)

        def text(values: list[Any]) -> list[Any]:
            for i in targets:
                cell = values[i]
                if isinstance(cell, str):
                    new = cell.strip()
                    if collapse:
                        new = " ".join(new.split())
                    new = {"none": new, "lower": new.casefold(), "upper": new.upper(), "title": new.title()}[case]
                    if new != cell:
                        stats["cells_changed"] += 1
                        values[i] = new
            return values
        stats["columns_changed"] = [columns[i] for i in targets]
        return mapping(text)
    if op == "standardise_dates":
        targets = _columns(columns, params.get("columns"), op)
        policy = params.get("on_ambiguous", "leave")
        if policy not in {"leave", "dmy", "mdy"}:
            raise TransformError("standardise_dates: on_ambiguous must be leave, dmy or mdy (an explicit choice).")

        def dates(values: list[Any]) -> list[Any]:
            for i in targets:
                kind, parsed = classify(values[i])
                new = None
                if kind == "date":
                    new = parsed.isoformat()
                elif kind == "date_ambiguous":
                    if policy == "leave":
                        stats["warnings"].append("ambiguous_left")
                        continue
                    import re as _re
                    a, b, y = (int(x) for x in _re.findall(r"\d+", str(values[i]))[:3])
                    day, month = (a, b) if policy == "dmy" else (b, a)
                    try:
                        new = date(y + (2000 if y < 100 else 0), month, day).isoformat()
                    except ValueError:
                        continue
                if new is not None and new != values[i]:
                    stats["cells_changed"] += 1
                    values[i] = new
            return values
        stats["columns_changed"] = [columns[i] for i in targets]
        return mapping(dates)
    if op in {"convert_type", "normalise_numbers"}:
        targets = _columns(columns, params.get("columns") or [params.get("column")], op)
        to = "decimal" if op == "normalise_numbers" else params.get("to")
        if to not in {"integer", "decimal", "date", "text"}:
            raise TransformError("convert_type: to must be integer, decimal, date or text.")
        on_error = params.get("on_error", "keep")
        if on_error not in {"keep", "null", "fail"}:
            raise TransformError("convert_type: on_error must be keep, null or fail.")

        def convert(values: list[Any]) -> list[Any]:
            for i in targets:
                cell = values[i]
                kind, parsed = classify(cell)
                if kind == "empty":
                    continue
                if to in {"integer", "decimal"}:
                    ok = kind in NUMERIC_KINDS and (to == "decimal" or parsed == parsed.to_integral_value())
                    new = store_number(parsed) if ok else None
                elif to == "date":
                    ok = kind == "date"
                    new = parsed.isoformat() if ok else None
                else:
                    ok, new = True, str(cell)
                if ok:
                    if new != cell:
                        stats["cells_changed"] += 1
                        values[i] = new
                elif on_error == "fail":
                    raise TransformError(f"{op}: '{cell}' in column '{columns[i]}' cannot be converted to {to}.")
                elif on_error == "null":
                    values[i] = None
                    stats["cells_changed"] += 1
                else:
                    stats["warnings"].append("not_converted")
            return values
        stats["columns_changed"] = [columns[i] for i in targets]
        return mapping(convert)
    if op == "merge_categories":
        index = _column(columns, params.get("column"), op)
        names = params.get("mapping")
        if not isinstance(names, dict) or not names:
            raise TransformError("merge_categories: a mapping of variant to canonical value is required.")

        def merge(values: list[Any]) -> list[Any]:
            if isinstance(values[index], str) and values[index] in names:
                values[index] = names[values[index]]
                stats["cells_changed"] += 1
            return values
        stats["columns_changed"] = [columns[index]]
        return mapping(merge)
    if op == "fill_missing":
        fills = params.get("values")
        strategy = params.get("strategy")
        if strategy is not None:
            raise TransformError("fill_missing: give explicit values; automatic imputation is not performed.")
        if not isinstance(fills, dict) or not fills:
            raise TransformError("fill_missing: a mapping of column to the value to insert is required.")
        targets = {_column(columns, c, op): v for c, v in fills.items()}

        def fill(values: list[Any]) -> list[Any]:
            for i, constant in targets.items():
                if is_blank(values[i]):
                    values[i] = encode_cell(constant)
                    stats["cells_changed"] += 1
            return values
        stats["columns_changed"] = [columns[i] for i in targets]
        return mapping(fill)
    if op == "drop_blank_rows":
        targets = _columns(columns, params["columns"], op) if params.get("columns") else list(range(len(columns)))
        return finish(columns, lambda rows: ((n, v, s) for n, v, s in rows
                                             if any(classify(v[i])[0] != "empty" for i in targets)))
    if op == "remove_rows":
        numbers = params.get("rows")
        if not isinstance(numbers, list):
            raise TransformError("remove_rows: a list of source row numbers is required.")
        drop = set(int(n) for n in numbers)
        stats["removed_rows"] = []

        def remove(rows: Iterator[Row]) -> Iterator[Row]:
            for n, v, s in rows:
                if n in drop:
                    stats["removed_rows"].append(n)
                else:
                    yield n, v, s
        return finish(columns, remove)
    if op == "deduplicate":
        keys = _columns(columns, params.get("keys"), op) if params.get("keys") else list(range(len(columns)))
        keep = params.get("keep", "first")
        if keep not in {"first", "last"}:
            raise TransformError("deduplicate: keep must be first or last.")
        stats["removed_rows"] = []

        def dedupe(rows: Iterator[Row]) -> Iterator[Row]:
            seen: dict[tuple[Any, ...], Row] = {}
            order: list[tuple[Any, ...]] = []
            for n, v, s in rows:
                key = tuple(normalise_key(v[i]) for i in keys)
                if key in seen:
                    if keep == "last":
                        stats["removed_rows"].append(seen[key][0])
                        seen[key] = (n, v, s)
                    else:
                        stats["removed_rows"].append(n)
                else:
                    seen[key] = (n, v, s)
                    order.append(key)
            for key in order:
                yield seen[key]
        stats["removed_rows"] = stats["removed_rows"]
        return finish(columns, dedupe)
    if op == "split_column":
        index = _column(columns, params.get("column"), op)
        delimiter = params.get("delimiter")
        names = params.get("names")
        if not delimiter or not isinstance(names, list) or not 2 <= len(names) <= 10:
            raise TransformError("split_column: give a delimiter and 2 to 10 names for the parts.")
        taken = {c.casefold() for c in columns}
        if any(str(n).casefold() in taken for n in names):
            raise TransformError("split_column: a new column name is already used.")

        def split(values: list[Any]) -> list[Any]:
            parts = ("" if values[index] is None else str(values[index])).split(delimiter, len(names) - 1)
            parts += [None] * (len(names) - len(parts))
            return values + [p.strip() if isinstance(p, str) else p for p in parts]
        stats["columns_changed"] = list(names)
        return mapping(split, columns + [str(n) for n in names])
    if op == "date_period":
        index = _column(columns, params.get("column"), op)
        period = params.get("period")
        if period not in {"year", "month", "quarter", "year_month", "weekday"}:
            raise TransformError("date_period: period must be year, month, quarter, year_month or weekday.")
        name = params.get("name") or f"{columns[index]}_{period}"
        if name.casefold() in {c.casefold() for c in columns}:
            raise TransformError(f"date_period: the column name '{name}' is already used.")

        def period_of(values: list[Any]) -> list[Any]:
            day = to_date(values[index])
            if day is None:
                stats["warnings"].append("not_a_date")
                return values + [None]
            return values + [{"year": day.year, "month": day.month, "quarter": f"Q{(day.month - 1) // 3 + 1}",
                              "year_month": day.strftime("%Y-%m"), "weekday": day.strftime("%A")}[period]]
        stats["columns_changed"] = [name]
        return mapping(period_of, columns + [name])
    if op == "group_aggregate":
        group = _columns(columns, params.get("group_by"), op) if params.get("group_by") else []
        aggregations = params.get("aggregations")
        if not isinstance(aggregations, list) or not aggregations:
            raise TransformError("group_aggregate: at least one aggregation is required.")
        specs = []
        for aggregation in aggregations:
            function = aggregation.get("function")
            if function not in {"sum", "count", "count_all", "count_distinct", "min", "max", "mean", "median"}:
                raise TransformError(f"group_aggregate: unsupported function '{function}'.")
            column = _column(columns, aggregation.get("column"), op) if function != "count_all" else None
            alias = aggregation.get("alias") or (f"{function}_{columns[column]}" if column is not None else "rows")
            specs.append((function, column, str(alias)))
        out_columns = [columns[i] for i in group] + [alias for _, _, alias in specs]
        if len({c.casefold() for c in out_columns}) != len(out_columns):
            raise TransformError("group_aggregate: two output columns would share a name; set an alias.")
        stats["excluded"] = defaultdict(int)

        def aggregate(rows: Iterator[Row]) -> Iterator[Row]:
            groups: dict[tuple[Any, ...], dict[str, Any]] = {}
            for n, v, _ in rows:
                key = tuple(v[i] for i in group)
                state = groups.get(key)
                if state is None:
                    if len(groups) >= MAX_GROUPS:
                        raise TransformError(f"group_aggregate: more than {MAX_GROUPS:,} groups; choose a coarser grouping.")
                    state = groups[key] = {"rows": [], "n": 0, "acc": [[] for _ in specs]}
                state["n"] += 1
                if len(state["rows"]) < LINEAGE_ROWS:
                    state["rows"].append(n)
                for slot, (function, column, alias) in enumerate(specs):
                    if column is None:
                        continue
                    cell = v[column]
                    kind, parsed = classify(cell)
                    if kind == "empty":
                        continue
                    if function in {"sum", "mean", "median"}:
                        if kind in NUMERIC_KINDS:
                            state["acc"][slot].append(parsed)
                        else:
                            stats["excluded"][alias] += 1
                    elif function in {"min", "max"}:
                        state["acc"][slot].append(parsed if kind in NUMERIC_KINDS or kind == "date" else str(cell))
                    else:
                        state["acc"][slot].append(str(normalise_key(cell)) if function == "count_distinct" else 1)
            for key, state in groups.items():
                out: list[Any] = list(key)
                for slot, (function, column, alias) in enumerate(specs):
                    items = state["acc"][slot]
                    if function == "count_all":
                        out.append(state["n"])
                    elif function in {"count"}:
                        out.append(len(items))
                    elif function == "count_distinct":
                        out.append(len(set(items)))
                    elif not items:
                        out.append(None)
                    elif function == "sum":
                        out.append(store_number(sum(items, Decimal(0))))
                    elif function == "mean":
                        out.append(store_number(sum(items, Decimal(0)) / len(items)))
                    elif function == "median":
                        ordered = sorted(items)
                        mid = len(ordered) // 2
                        out.append(store_number(ordered[mid] if len(ordered) % 2 else (ordered[mid - 1] + ordered[mid]) / 2))
                    else:
                        try:
                            best = (min if function == "min" else max)(items)
                        except TypeError:
                            best = (min if function == "min" else max)(str(i) for i in items)
                        out.append(store_number(best) if isinstance(best, Decimal) else
                                   best.isoformat() if isinstance(best, date) else best)
                rows_text = ",".join(str(r) for r in state["rows"]) + (f",…(+{state['n'] - LINEAGE_ROWS})" if state["n"] > LINEAGE_ROWS else "")
                yield (min(state["rows"]) if state["rows"] else 0), [encode_cell(x) for x in out], f"{dataset_id}:{rows_text}"
        return finish(out_columns, aggregate)
    if op == "pivot":
        index = _columns(columns, params.get("index"), op)
        across = _column(columns, params.get("columns"), op)
        value = _column(columns, params.get("values"), op)
        function = params.get("function", "sum")
        if function not in {"sum", "count"}:
            raise TransformError("pivot: function must be sum or count.")
        holder: dict[str, list[str]] = {}

        def pivot(rows: Iterator[Row]) -> Iterator[Row]:
            table: dict[tuple[Any, ...], dict[str, Decimal]] = {}
            heads: list[str] = []
            for _, v, _ in rows:
                head = "(blank)" if classify(v[across])[0] == "empty" else str(v[across])
                if head not in heads:
                    if len(heads) >= MAX_PIVOT_COLUMNS:
                        raise TransformError(f"pivot: more than {MAX_PIVOT_COLUMNS} distinct values in '{columns[across]}'.")
                    heads.append(head)
                cell = table.setdefault(tuple(v[i] for i in index), {})
                number = to_decimal(v[value])
                if function == "count":
                    cell[head] = cell.get(head, Decimal(0)) + (1 if classify(v[value])[0] != "empty" else 0)
                elif number is not None:
                    cell[head] = cell.get(head, Decimal(0)) + number
                else:
                    stats["warnings"].append("not_numeric")
            holder["heads"] = heads
            for position, (key, cell) in enumerate(table.items(), 1):
                yield position, [encode_cell(k) for k in key] + [store_number(cell[h]) if h in cell else None
                                                                  for h in heads], f"{dataset_id}:pivot"
        # Output column names depend on the data, so they are known after reading it.
        stage = finish([columns[i] for i in index], pivot)
        stage.columns = [columns[i] for i in index]
        stage.stats["dynamic_columns"] = holder
        return stage
    if op == "unpivot":
        ids = _columns(columns, params.get("id_columns"), op)
        values = _columns(columns, params.get("value_columns"), op)
        name_col, value_col = params.get("name_column", "variable"), params.get("value_column", "value")
        out_columns = [columns[i] for i in ids] + [name_col, value_col]

        def unpivot(rows: Iterator[Row]) -> Iterator[Row]:
            for n, v, s in rows:
                for i in values:
                    yield n, [v[j] for j in ids] + [columns[i], v[i]], s
        return finish(out_columns, unpivot)
    raise TransformError(f"Unsupported operation '{op}'. Supported: select, rename, filter, sort, derive, "
                         "standardise_text, standardise_dates, convert_type, normalise_numbers, merge_categories, "
                         "fill_missing, drop_blank_rows, remove_rows, deduplicate, split_column, date_period, limit, "
                         "group_aggregate, pivot, unpivot, combine.")


def validate_steps(columns: list[str], steps: list[dict[str, Any]], dataset_id: str = "x") -> list[str]:
    """Check every step against the columns it would receive. Returns the output columns."""
    if not isinstance(steps, list) or not steps:
        raise TransformError("At least one step is required.")
    if len(steps) > 20:
        raise TransformError("A transformation may have at most 20 steps.")
    current = list(columns)
    for number, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise TransformError(f"Step {number} must be an object with op and params.")
        try:
            stage = compile_step(step, current, dataset_id)
        except TransformError as exc:
            raise TransformError(f"Step {number} ({step.get('op')}): {exc}") from exc
        current = stage.columns
    return current


def run(store: DatasetStore, *, engagement_id: str, org_id: str, user_id: str | None, inputs: list[dict[str, Any]],
        steps: list[dict[str, Any]], name: str | None = None, kind: str = "transform") -> dict[str, Any]:
    """Apply ``steps`` to one dataset (``combine`` takes several) and store the result as a new dataset."""
    started = time.monotonic()
    first = inputs[0]
    columns = [c["name"] for c in first["columns"]]
    sources: list[Iterator[Row]] = [_source_rows(store, first)]
    head = steps[0]
    if head.get("op") == "combine":
        pass  # handled below
    stages: list[Stage] = []
    current = list(columns)
    iterator: Iterator[Row]
    if head.get("op") == "combine":
        iterator, current, combine_stats = _combine(store, inputs, head.get("params") or {})
        stages.append(Stage("combine", current, lambda rows: rows, combine_stats))
        remaining = steps[1:]
    else:
        iterator, remaining = sources[0], steps
    for number, step in enumerate(remaining, 1):
        if step.get("op") == "combine":
            raise TransformError("combine must be the first step.")
        try:
            stage = compile_step(step, current, first["id"])
        except TransformError as exc:
            raise TransformError(f"Step {number} ({step.get('op')}): {exc}") from exc
        iterator = stage.apply(iterator)
        current = stage.columns
        stages.append(stage)
    # Pivot output columns are known only after reading, so write after peeking.
    dynamic = next((s.stats.get("dynamic_columns") for s in stages if s.stats.get("dynamic_columns") is not None), None)
    parents = [d["id"] for d in inputs]
    lineage = [e for d in inputs for e in (d.get("lineage") or [])]
    lineage.append({"operation": kind, "inputs": parents, "steps": steps})
    version = 1 + max(d.get("version", 1) for d in inputs)
    output_name = name or f"{first['name']} (derived)"
    if dynamic is not None:
        materialised = list(islice(iterator, MAX_OUTPUT_ROWS + 1))
        current = current + list(dynamic.get("heads", []))
        iterator = iter(materialised)
    dataset_id = store.create(engagement_id=engagement_id, org_id=org_id, kind="derived", name=output_name,
                              columns=current, created_by=user_id, parent_ids=parents, version=version, lineage=lineage)
    written = 0
    try:
        def limited() -> Iterator[Row]:
            nonlocal written
            for item in iterator:
                written += 1
                if written > MAX_OUTPUT_ROWS:
                    raise TransformError(f"The result would exceed {MAX_OUTPUT_ROWS:,} rows.")
                yield item
        store.append(dataset_id, len(current), ((i, v, s or f"{first['id']}:{n}") for i, (n, v, s) in enumerate(limited(), 1)))
    except TransformError:
        store.finish(dataset_id, 0, "FAILED")
        raise
    steps_out = [{k: (v if k != "excluded" else dict(v)) for k, v in s.stats.items() if k != "dynamic_columns"}
                 for s in stages]
    for stats in steps_out:
        stats["removed_rows"] = stats.get("removed_rows", [])[:1000]
    warnings = []
    for stats in steps_out:
        counts = {code: stats["warnings"].count(code) for code in set(stats["warnings"])}
        warnings += [{"step": stats["op"], "code": code, "count": count} for code, count in counts.items()]
        for column, count in (stats.get("excluded") or {}).items():
            warnings.append({"step": stats["op"], "code": "non_numeric_excluded", "column": column, "count": count})
        for code in set(stats.get("issues") or []):
            warnings.append({"step": stats["op"], "code": code, "count": stats["issues"].count(code)})
    summary = {"rows_in": steps_out[0]["rows_in"] if steps_out else 0, "rows_out": written,
               "steps": [{k: v for k, v in s.items() if k not in {"warnings", "issues"}} for s in steps_out]}
    operation_id = store.record(engagement_id=engagement_id, kind=kind, inputs=parents, outputs=[dataset_id],
                                spec={"steps": steps, "name": output_name}, summary=summary, status="COMPLETED",
                                warnings=warnings, created_by=user_id, duration_ms=int((time.monotonic() - started) * 1000))
    store.finish(dataset_id, written, "READY", [{"index": i, "name": n} for i, n in enumerate(current)],
                 {"operation_id": operation_id, "scope": {"rows_loaded": written, "complete": True},
                  "warnings": warnings, "derived_from": parents})
    return {"dataset": store.get(dataset_id), "operation_id": operation_id, "summary": summary, "warnings": warnings}


def _source_rows(store: DatasetStore, dataset: dict[str, Any]) -> Iterator[Row]:
    for number, values in store.iter_rows(dataset["id"]):
        yield number, values, f"{dataset['id']}:{number}"


def _combine(store: DatasetStore, inputs: list[dict[str, Any]], params: dict[str, Any]) -> tuple[Iterator[Row], list[str], dict[str, Any]]:
    if len(inputs) < 2:
        raise TransformError("combine: select at least two datasets.")
    order: list[str] = []
    for dataset in inputs:
        for column in dataset["columns"]:
            key = column["name"].strip().casefold()
            if key not in order:
                order.append(key)
    labels = {}
    for dataset in inputs:
        for column in dataset["columns"]:
            labels.setdefault(column["name"].strip().casefold(), column["name"])
    names = [labels[k] for k in order]
    add_source = params.get("add_source_column", True)
    stats: dict[str, Any] = {"op": "combine", "rows_in": 0, "rows_out": 0, "cells_changed": 0, "columns_changed": [],
                             "warnings": []}
    missing = {d["name"]: [labels[k] for k in order if k not in {c["name"].strip().casefold() for c in d["columns"]}]
               for d in inputs}
    for dataset_name, absent in missing.items():
        if absent:
            stats["warnings"].append("columns_missing_in_input")
            stats.setdefault("missing_columns", {})[dataset_name] = absent

    def rows() -> Iterator[Row]:
        number = 0
        for dataset in inputs:
            position = {c["name"].strip().casefold(): i for i, c in enumerate(dataset["columns"])}
            for _, values in store.iter_rows(dataset["id"]):
                number += 1
                stats["rows_in"] += 1
                out = [values[position[k]] if k in position else None for k in order]
                yield number, out + ([dataset["name"]] if add_source else []), f"{dataset['id']}:{number}"
    return rows(), names + (["_source_dataset"] if add_source else []), stats


def preview(store: DatasetStore, inputs: list[dict[str, Any]], steps: list[dict[str, Any]],
            limit: int = PREVIEW_ROWS) -> dict[str, Any]:
    """Validate and run the steps on the first rows only, writing nothing."""
    first = inputs[0]
    current = [c["name"] for c in first["columns"]]
    if steps and steps[0].get("op") == "combine":
        iterator, current, _ = _combine(store, inputs, steps[0].get("params") or {})
        steps = steps[1:]
    else:
        iterator = _source_rows(store, first)
    sample = islice(iterator, limit)
    stages = []
    for number, step in enumerate(steps, 1):
        try:
            stage = compile_step(step, current, first["id"])
        except TransformError as exc:
            raise TransformError(f"Step {number} ({step.get('op')}): {exc}") from exc
        sample = stage.apply(sample)
        current = stage.columns
        stages.append(stage)
    rows = [{"row": n, "values": v} for n, v, _ in islice(sample, limit)]
    dynamic = next((s.stats.get("dynamic_columns") for s in stages if s.stats.get("dynamic_columns")), None)
    if dynamic:
        current = current + list(dynamic.get("heads", []))
    return {"columns": current, "rows": rows,
            "note": f"Preview of the first {limit} input rows only; counts describe that sample.",
            "steps": [{k: v for k, v in s.stats.items() if k not in {"warnings", "issues", "excluded", "dynamic_columns"}}
                      for s in stages]}
