"""GST and ROU tools inside the central chat turn.

Each tool: load the evidence, work out which file is which and which values are meant (asking when that is not clear), run the ported
engine, and deliver the files the user asked for through the artifact service. A workbook in the reference tool's layout is the default;
Word, PDF, PowerPoint, Markdown, text and CSV come from the report model built from the same results.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import Any

from audit_agent.agent import capabilities, chat_inputs as ci
from audit_agent.agent import data_tools, task_router
from audit_agent.finance import gst, gst_workbook, rou, rou_workbook
from audit_agent.finance import inputs as inputs_mod
from audit_agent.output import build, deliver
from audit_agent.output import model as m

KINDS = {"gst_1_3b": "GSTR-1 against GSTR-3B", "gst_2b": "GSTR-2B against the purchase register", "rou": "ROU lease schedule (Ind AS 116)"}
TOOL = {"gst_1_3b": "reconcile_gstr1_vs_3b", "gst_2b": "reconcile_gstr2b_vs_books", "rou": "rou_schedule"}
BASE = {"gst_1_3b": "gstr1_vs_3b", "gst_2b": "gstr2b_vs_books", "rou": "rou_lease"}
CAUTION = ("This workpaper applies the rules of the reference tool it was ported from; it has not had an independent accuracy assessment. "
           "Check differences against the source returns and records before relying on them.")


def _ask(service: Any, prepared: Any, references: list[dict[str, Any]], stream: Any, kind: str, plan: Any, question: str, options: list[str], field: str,
         extra_pending: dict[str, Any] | None = None, hints: dict[str, Any] | None = None) -> None:
    service._remember_pending(prepared, {"kind": "finance", "finance_kind": kind, "prompt": plan.prompt, "field": field, "question": question, "options": options,
                                         "hints": hints or {}, "evidence_ids": list(prepared.turn_evidence_ids), **(extra_pending or {})})
    body = question + ("\n\n" + "\n".join(f"- {o}" for o in options) if options else "")
    service._finish_assistant_turn(prepared, body, "NEEDS_INPUT", references, stream,
                                   extra={"clarification": {"question": question, "options": options, "field": field}})


def _fail(service: Any, prepared: Any, stream: Any, code: str, message: str) -> None:
    service._fail_assistant_turn(prepared, code, message, stream)


NO_FILE = " No file has been created yet."


def _file_requested(plan: Any) -> bool:
    return True  # each of these tools delivers a workbook by default, so a stop before the engine always means no file yet


def _ask_inputs(service: Any, prepared: Any, references: list[dict[str, Any]], stream: Any, kind: str, plan: Any, question: str, field: str, inputs: ci.Inputs,
                options: list[str] | None = None, asked: list[str] | None = None) -> None:
    """Ask for what is missing and keep what is known in this session (never outside it)."""
    question = question + (NO_FILE if _file_requested(plan) else "")
    service._remember_pending(prepared, {"kind": "finance", "finance_kind": kind, "prompt": plan.prompt, "field": field, "question": question, "options": options or [],
                                         "collect": True, "asked": asked or [], "roles_for": {"gst_1_3b": "gst_1_3b", "gst_2b": "gst_2b"}.get(kind),
                                         "hints": {"inputs": inputs.to_json()}, "evidence_ids": list(prepared.turn_evidence_ids)})
    body = question + ("\n\n" + "\n".join(f"- {o}" for o in options) if options else "")
    service._finish_assistant_turn(prepared, body, "NEEDS_INPUT", references, stream, extra={"clarification": {"question": question, "options": options or [], "field": field}})


def _origin(inputs: ci.Inputs, tables: dict[str, ci.PastedTable], files: list[dict[str, Any]], facts: list[str] | None = None) -> tuple[str, list[dict[str, Any]]]:
    """A sentence and the structured list saying where the inputs of a result came from."""
    uploaded = [f for f in files if f.get("origin") not in (ci.PASTED, ci.USER)]
    scratch = ci.Inputs()
    scratch.facts = {k: v for k, v in inputs.facts.items() if facts and k in facts}
    used = list(tables.values())
    return ci.describe_origin(scratch, used, [u["filename"] for u in uploaded], list(scratch.facts)), ci.public_origins(scratch, used, uploaded)


def _covered(inputs: ci.Inputs, key: str, required: set[str], hints: dict[str, Any]) -> bool:
    """The message itself supplies every side (stated figures or pasted tables): evidence selected earlier in the session is then not used."""
    found, _ = ci.assign_roles(key, inputs.tables, hints.get("table_roles")) if inputs.tables else ({}, None)
    return required <= set(found)


def _real_ids(datasets: list[dict[str, Any]]) -> list[str]:
    return [d["id"] for d in datasets if not str(d["id"]).startswith("pasted:")]


def _pasted_datasets(service: Any, prepared: Any, references: list[dict[str, Any]], stream: Any, kind: str, key: str, plan: Any, inputs: ci.Inputs, hints: dict[str, Any],
                     validate: Any, what: str) -> tuple[list[dict[str, Any]], dict[str, ci.PastedTable], dict[str, str]] | None:
    """Pasted tables as dataset descriptions the loaders accept, with their roles. None when a question or a refusal was sent instead."""
    if not inputs.tables:
        return [], {}, {}
    found, question = ci.assign_roles(key, inputs.tables, hints.get("table_roles"))
    if question:
        _ask_inputs(service, prepared, references, stream, kind, plan, question, "table_roles", inputs, asked=["table_roles"])
        return None
    problems: list[str] = []
    bad: list[ci.PastedTable] = []
    for role, table in found.items():
        issues = validate(role, table)
        if issues:
            problems += issues
            bad.append(table)
    if problems:
        inputs.tables = [t for t in inputs.tables if t not in bad]  # an unusable table is not carried: the user attaches the file or pastes a complete one
        _ask_inputs(service, prepared, references, stream, kind, plan, "I cannot use the pasted data for " + what + " because " + "; ".join(problems) +
                    ". Attach the underlying files (Excel or CSV), or paste a complete table. I have not filled in or guessed any value.", "attach_or_paste", inputs, asked=["attach_or_paste"])
        return None
    datasets, tables, roles = [], {}, {}
    for number, (role, table) in enumerate(found.items(), 1):
        d = ci.dataset_like(table, number, name=f"Pasted table: {table.label or role} (chat)")
        datasets.append(d)
        tables[d["id"]] = table
        roles[d["evidence_id"]] = role
    return datasets, tables, roles


def _file_meta(service: Any, prepared: Any, dataset: dict[str, Any], role: str) -> dict[str, Any]:
    if dataset.get("origin") == ci.PASTED:
        return {"role": role, "filename": dataset["name"], "evidence_id": "none (pasted in chat)", "sha256": dataset.get("sha256"), "rows": dataset["row_count"], "sheet": None,
                "origin": ci.PASTED}
    try:
        item = service.platform.evidence.get_evidence(dataset["evidence_id"], prepared.user) or {}
    except Exception:
        item = {}
    return {"role": role, "filename": item.get("original_filename") or dataset["name"], "evidence_id": dataset["evidence_id"], "sha256": item.get("sha256"),
            "rows": dataset["row_count"], "sheet": dataset.get("sheet")}


def _missing_message(error: inputs_mod.MissingColumns) -> str:
    return (f"I could not find a column for {', '.join(error.missing)} in {error.dataset}. The columns I saw are: {', '.join(error.headers[:25])}. "
            "Check that the file has those columns (the names can differ), or attach the right file, and ask again. Nothing was produced.")


def run(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, kind: str, hints: dict[str, Any] | None = None,
        user_text: str | None = None) -> None:
    hints = dict(hints or {})
    raw = (user_text or plan.prompt).strip()
    tables = ci.find_tables(raw)
    inputs = ci.Inputs.from_json(hints.get("inputs"))
    inputs.add_tables(tables)
    hints["_inputs"], hints["_words"] = inputs, ci.remove_tables(raw, tables)
    hints["_source"] = f"your message {sum(1 for m in prepared.agent.messages if m.get('role') == 'user') + 1}"
    prepared.agent.messages.append({"role": "user", "content": raw})
    try:
        {"gst_1_3b": _run_1_3b, "gst_2b": _run_2b, "rou": _run_rou}[kind](service, prepared, plan, references, stream, hints)
    except Exception as exc:  # an engine or input failure is reported, never as a result
        _fail(service, prepared, stream, f"{kind}_failed", f"The {KINDS[kind]} could not be completed ({type(exc).__name__}: {str(exc)[:200]}). Nothing was produced.")


def _datasets(service: Any, prepared: Any, stream: Any) -> list[dict[str, Any]] | None:
    stream.publish("tool_start", {"step": 1, "tool": "load_datasets", "arguments": {"evidence_ids": list(prepared.turn_evidence_ids)}})
    data = service.platform.datasets
    loaded = data.for_evidence(prepared.engagement_id, prepared.user, list(prepared.turn_evidence_ids))
    datasets = loaded["datasets"]
    stream.publish("tool_result", {"step": 1, "ok": bool(datasets), "tool": "load_datasets", **({"data": {"datasets": [data.public(d) for d in datasets], "skipped": loaded["skipped"]}} if datasets
                                                                                       else {"error": "No attached file could be read as a table."})})
    return datasets or None


def _roles(datasets: list[dict[str, Any]], patterns: dict[str, str], hints: dict[str, Any]) -> dict[str, str | None]:
    """Role of each evidence file: from the user's answer, else from the file name."""
    by_evidence: dict[str, list[dict[str, Any]]] = {}
    for dataset in datasets:
        by_evidence.setdefault(dataset["evidence_id"], []).append(dataset)
    chosen = hints.get("roles") or {}
    roles: dict[str, str | None] = {}
    for evidence_id, group in by_evidence.items():
        roles[evidence_id] = chosen.get(evidence_id) or inputs_mod.role_of(group[0]["name"].split(" / ")[0], patterns)
    return roles


def _finish(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, kind: str, *, content: str, finance: dict[str, Any],
            xlsx_writer: Any, report: dict[str, Any], files: list[dict[str, Any]], dataset_ids: list[str], stream_rows: Any = None) -> None:
    specs = deliver.specs_from(plan.deliverables or task_router.deliverables(plan.prompt)) or [{"format": "xlsx", "style": "table", "content": "workpaper"}]
    made: list[dict[str, Any]] = []
    step = data_tools.FILE_STEP
    for spec in specs:
        if spec["format"] == "xlsx":
            made += data_tools.publish_artifacts(service, prepared, stream, [data_tools.make_artifact(
                service, prepared, stream, filename=f"{BASE[kind]}_workpaper.xlsx", file_type="xlsx", kind="workpaper", description=report["title"], dataset_ids=dataset_ids,
                generator=f"finance.{BASE[kind]}", writer=xlsx_writer)], step=step)
            step += 5
    rest = [s for s in specs if s["format"] != "xlsx"]
    if rest:
        made += deliver.deliver(service, prepared, stream, report, rest, base=BASE[kind], step=step, dataset_ids=dataset_ids, stream_rows=stream_rows)
    ready = [a for a in made if a["status"] == "READY"]
    failed = [a for a in made if a["status"] != "READY"]
    if ready:
        content += "\n\n**Files:** " + "; ".join(a["filename"] for a in ready) + " (attached below)."
    for a in failed:
        content += f"\n\n**File not created:** {a['filename']}: {a['error']}"
    content += f"\n\n_{CAUTION}_"
    status = "FAILED_OUTPUT" if made and not ready else "COMPLETED_WITH_WARNINGS" if failed or finance.get("warnings") else "COMPLETED"
    prepared.session.pop("pending_plan", None)
    prepared.work.vouched = "worked out by the finance engine, with its own checks in the report"
    service._finish_assistant_turn(prepared, content, status, references, stream, extra={"finance": finance, "artifacts": made})


def _report(service: Any, prepared: Any, plan: Any, title: str, summary: str, kv: list[list[Any]], tables: list[dict[str, Any]], findings: list[dict[str, Any]],
            assumptions: list[str], limitations: list[str], datasets: list[dict[str, Any]]) -> dict[str, Any]:
    report = build._new(service, prepared, title, plan.prompt)
    sections = [m.section("Summary", m.tagged(m.paragraph(summary), "narrative")), m.section("Key figures", m.keyvalue(kv))]
    sections += [m.section(t["caption"], m.tagged(t, "matrix")) for t in tables]
    sections += [m.section("Items needing attention", m.tagged(f, "findings")) for f in findings]
    sections += [build.limitations_section(assumptions, limitations, False), build.evidence_section(service, prepared, datasets, [])]
    sections[-2]["blocks"].append(m.caveat(CAUTION))
    return build.finish(report, sections)


def _fmt(value: Any) -> str:
    return f"{value:,.2f}" if isinstance(value, (Decimal, float)) else str(value)


# ---------------------------------------------------------------- GSTR-1 vs 3B

def _run_1_3b(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, hints: dict[str, Any]) -> None:
    inputs, words = hints["_inputs"], hints["_words"]
    rows, gaps = ci.stated_returns(words)  # return figures written in the sentence (every one of GSTIN, month, taxable value, IGST, CGST, SGST)
    for role in ("3b", "1"):
        table = ci.stated_returns_table(rows, role)
        if table.rows:
            inputs.add_tables([table])
    datasets = (_datasets(service, prepared, stream) or []) if prepared.turn_evidence_ids and not _covered(inputs, "gst_1_3b", {"3b", "1"}, hints) else []
    if not datasets and not inputs.tables:
        why = ("What I could not read: " + "; ".join(gaps) + ". ") if gaps else ""
        return _ask_inputs(service, prepared, references, stream, "gst_1_3b", plan,
                           why + "To compare GSTR-1 with GSTR-3B I need, for each return, the GSTIN, the month, the taxable value, IGST, CGST and SGST. Attach the two return summaries "
                           "(Excel or CSV), or write the figures here or paste them as a table. This compares return summaries; it is not an invoice-level check.",
                           "gst_figures", inputs, asked=["gst_figures"])
    pasted = _pasted_datasets(service, prepared, references, stream, "gst_1_3b", "gst_1_3b", plan, inputs, hints,
                              lambda role, table: ci.validate_returns(table, role)[0], "GSTR-1 against GSTR-3B")
    if pasted is None:
        return None
    pasted_sets, pasted_tables, pasted_roles = pasted
    datasets = datasets + pasted_sets
    hints = {**hints, "roles": {**(hints.get("roles") or {}), **pasted_roles}}
    roles = _roles(datasets, inputs_mod.GST_1_3B_ROLES, hints)
    ids = list(roles)
    if len(ids) != 2 or set(roles.values()) != {"3b", "1"}:
        names = {d["evidence_id"]: d["name"].split(" / ")[0] for d in datasets}
        if len(ids) == 2:
            question = ("I need exactly two files: the GSTR-3B summary and the GSTR-1 summary, and I could not tell which is which from their names. "
                        "Tell me, for example: \"" + names[ids[0]] + " is the GSTR-3B\".")
            return _ask(service, prepared, references, stream, "gst_1_3b", plan, question, list(names.values()), "gst_roles",
                        {"role_words": inputs_mod.GST_1_3B_ROLES, "files": [{"id": i, "filename": names[i]} for i in ids], "hints": {"inputs": inputs.to_json()}})
        have = ", ".join(sorted(names.values())) or "nothing yet"
        missing_role = "GSTR-1" if "3b" in roles.values() else "GSTR-3B"
        return _ask_inputs(service, prepared, references, stream, "gst_1_3b", plan,
                           f"I have {have}. I still need the {missing_role} return summary: attach it, or write its figures here (GSTIN, month, taxable value, IGST, CGST, SGST).",
                           "gst_figures", inputs, asked=["gst_figures"])
    by_role = {role: [d for d in datasets if d["evidence_id"] == eid] for eid, role in roles.items()}
    stream.publish("tool_start", {"step": 2, "tool": TOOL["gst_1_3b"], "arguments": {"gstr3b": by_role["3b"][0]["name"], "gstr1": by_role["1"][0]["name"]}})
    store = ci.PastedStore(service.platform.datasets.store, pasted_tables)
    rows3b: list[gst.ReturnRow] = []
    rows1: list[gst.ReturnRow] = []
    infos: list[dict[str, Any]] = []
    try:
        for role, target in (("3b", rows3b), ("1", rows1)):
            for dataset in by_role[role]:
                try:
                    got, info = inputs_mod.returns_from_dataset(store, dataset, role)
                except inputs_mod.MissingColumns as error:
                    if len(by_role[role]) > 1:
                        continue  # another sheet of the same file may hold the return summary
                    raise
                target.extend(got)
                infos.append({"file": dataset["name"], **info})
    except inputs_mod.MissingColumns as error:
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": TOOL["gst_1_3b"], "error": str(error)})
        return _fail(service, prepared, stream, "missing_columns", _missing_message(error))
    if not rows3b or not rows1:
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": TOOL["gst_1_3b"], "error": "no returns read"})
        return _fail(service, prepared, stream, "no_returns", "No GSTIN and period rows could be read from one of the files, so nothing was reconciled.")
    result = gst.reconcile_1_vs_3b(rows3b, rows1)
    summary = gst.summary_1_vs_3b(result, len(rows1))
    counts = summary["counts"]
    stream.publish("tool_result", {"step": 2, "ok": True, "tool": TOOL["gst_1_3b"], "data": {"summary": {**summary, "counts": counts}, "columns_used": infos}})
    files = [_file_meta(service, prepared, by_role["3b"][0], "GSTR-3B"), _file_meta(service, prepared, by_role["1"][0], "GSTR-1")]
    content = (f"Reconciled **{summary['returns']}** GSTR-3B return(s) with GSTR-1 on GSTIN and month (tolerance ₹{summary['tolerance']['tax']}): "
               f"**{counts['Matched']}** matched, **{counts['Tax Matched - Taxable Difference']}** tax matched with a taxable-value difference, "
               f"**{counts['Mismatch']}** mismatch, **{counts['Missing GSTR-1']}** with no GSTR-1."
               + (f" {summary['gstr1_without_3b']} GSTR-1 return(s) had no GSTR-3B." if summary["gstr1_without_3b"] else ""))
    exceptions = [r for r in result if r["status"] != "Matched"]
    if exceptions:
        content += "\n\n" + "\n".join(f"- {r['month']} {r['gstin']}: {r['status']}" + (f" (tax difference {_fmt(r['d_tax'])}, taxable difference {_fmt(r['d_taxable'])})" if r["has_gstr1"] else "") for r in exceptions[:8])
    origin_text, origins = _origin(inputs, pasted_tables, files)
    if origin_text and pasted_tables:
        content += "\n\n" + origin_text + " This compares return summaries (one row per GSTIN and month), not invoices."
    assumptions = [f"3B comparable tax is table 3.1(a) + 3.1(b); comparable taxable value is 3.1(a) + 3.1(b) + 3.1(c) (columns used: {i['file']}: {i['columns']})." for i in infos[:2]]
    if pasted_tables:
        assumptions.append(origin_text)
    assumptions += [f"{i['file']}: {i['rows_added_into_a_return']} extra row(s) for a GSTIN and month were added into that return." for i in infos if i["rows_added_into_a_return"]]
    limits = ["Portal PDF returns, GSTR-1 amendments, interest and ITC are not read or compared; the inputs are return summary tables."] + \
             [f"{i['file']}: {i['rows_skipped']} row(s) without a GSTIN or readable month were left out." for i in infos if i["rows_skipped"]]
    columns = ["GSTIN", "Month", "Status", "3B taxable", "3B tax", "GSTR-1 taxable", "GSTR-1 tax", "Taxable difference", "Tax difference"]
    table_rows = [[r["gstin"], r["month"], r["status"], r["b3"]["taxable"], r["b3"]["igst"] + r["b3"]["cgst"] + r["b3"]["sgst"],
                   r["g1"]["taxable"] if r["g1"] else "-", (r["g1"]["igst"] + r["g1"]["cgst"] + r["g1"]["sgst"]) if r["g1"] else "-", r["d_taxable"] if r["g1"] else "-",
                   r["d_tax"] if r["g1"] else "-"] for r in result]
    report = _report(service, prepared, plan, "GSTR-1 vs GSTR-3B reconciliation", content.split("\n\n")[0].replace("**", ""),
                     [["Returns reconciled", summary["returns"]], *[[s, counts[s]] for s in gst.STATUSES], ["Tolerance (rupees)", summary["tolerance"]["tax"]]],
                     [m.table(columns, table_rows, "Reconciliation by return")],
                     [m.table(columns, [row for row, r in zip(table_rows, result) if r["status"] != "Matched"] or [["", "", "None", "", "", "", "", "", ""]], "Returns that are not matched")],
                     assumptions, limits, by_role["3b"] + by_role["1"])
    finance = {"kind": "gst_1_3b", "inputs": origins, "summary": {**summary, "counts": counts}, "assumptions": assumptions, "limitations": limits,
               "rows": [{k: (str(v) if isinstance(v, Decimal) else v) for k, v in r.items() if k in ("gstin", "month", "status")} for r in result[:200]]}
    _finish(service, prepared, plan, references, stream, "gst_1_3b", content=content, finance=finance, report=report, files=files,
            xlsx_writer=lambda target: gst_workbook.write_1_vs_3b(target, result, summary, files), dataset_ids=_real_ids(by_role["3b"] + by_role["1"]))


# ------------------------------------------------------- GSTR-2B vs purchase register

def _run_2b(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, hints: dict[str, Any]) -> None:
    inputs, words = hints["_inputs"], hints["_words"]
    datasets = (_datasets(service, prepared, stream) or []) if prepared.turn_evidence_ids and not _covered(inputs, "gst_2b", {"2b", "books"}, hints) else []
    if not datasets and not inputs.tables:
        explanation = ci.totals_only(words, "gst_2b")
        if explanation:
            return _ask_inputs(service, prepared, references, stream, "gst_2b", plan, explanation.replace(" No file has been created.", ""), "invoice_rows", inputs, asked=["invoice_rows"])
        return _ask_inputs(service, prepared, references, stream, "gst_2b", plan,
                           "To reconcile GSTR-2B with the purchase register I need the invoices: attach the GSTR-2B download and the purchase register (Excel or CSV), or paste both "
                           "as tables with the supplier GSTIN, invoice number, invoice date, taxable value and tax on every row.", "invoice_rows", inputs, asked=["invoice_rows"])
    pasted = _pasted_datasets(service, prepared, references, stream, "gst_2b", "gst_2b", plan, inputs, hints,
                              lambda role, table: ci.validate_invoices(table, "g2b" if role == "2b" else "books"), "GSTR-2B against the purchase register")
    if pasted is None:
        return None
    pasted_sets, pasted_tables, pasted_roles = pasted
    datasets = datasets + pasted_sets
    hints = {**hints, "roles": {**(hints.get("roles") or {}), **pasted_roles}}
    roles = _roles(datasets, inputs_mod.GST_2B_ROLES, hints)
    ids = list(roles)
    if len(ids) != 2 or set(roles.values()) != {"2b", "books"}:
        names = {d["evidence_id"]: d["name"].split(" / ")[0] for d in datasets}
        if len(ids) != 2:
            have = ", ".join(sorted(names.values())) or "nothing yet"
            missing_role = "purchase register" if "2b" in roles.values() else "GSTR-2B download"
            return _ask_inputs(service, prepared, references, stream, "gst_2b", plan,
                               f"I have {have}. I still need the {missing_role}: attach it, or paste it as a table (supplier GSTIN, invoice number, date, taxable value, tax).",
                               "invoice_rows", inputs, asked=["invoice_rows"])
        return _ask(service, prepared, references, stream, "gst_2b", plan,
                    f"I could not tell from the names which file is GSTR-2B and which is the purchase register. Tell me, for example: \"{names[ids[0]]} is the GSTR-2B\".",
                    list(names.values()), "gst_roles", {"role_words": inputs_mod.GST_2B_ROLES, "files": [{"id": i, "filename": names[i]} for i in ids], "hints": {"inputs": inputs.to_json()}})
    by_role = {role: [d for d in datasets if d["evidence_id"] == eid] for eid, role in roles.items()}
    stream.publish("tool_start", {"step": 2, "tool": TOOL["gst_2b"], "arguments": {"gstr2b": by_role["2b"][0]["name"], "books": by_role["books"][0]["name"]}})
    store = ci.PastedStore(service.platform.datasets.store, pasted_tables)
    g2b: list[gst.Invoice] = []
    books: list[gst.Invoice] = []
    infos: list[dict[str, Any]] = []
    used_sheets: list[str] = []
    try:
        for side, role, target in (("g2b", "2b", g2b), ("books", "books", books)):
            errors = []
            for dataset in by_role[role]:
                try:
                    got, info = inputs_mod.invoices_from_dataset(store, dataset, side, start_id=1 + len(g2b) + len(books) + 1000 * (side == "books"))
                except inputs_mod.MissingColumns as error:
                    errors.append(error)
                    continue
                target.extend(got)
                infos.append({"file": dataset["name"], "side": side, **info})
                used_sheets.append(dataset["name"])
            if not target and errors:
                raise errors[0]
    except inputs_mod.MissingColumns as error:
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": TOOL["gst_2b"], "error": str(error)})
        return _fail(service, prepared, stream, "missing_columns", _missing_message(error))
    if not g2b or not books:
        stream.publish("tool_result", {"step": 2, "ok": False, "tool": TOOL["gst_2b"], "error": "no invoices read"})
        return _fail(service, prepared, stream, "no_invoices", "No invoice rows could be read from one of the files, so nothing was reconciled.")
    reliable = any(info.get("taxable_column") for info in infos if info["side"] == "books")
    result = gst.reconcile_invoices(books, g2b, taxable_reliable=reliable)
    vendors = gst.vendor_summary(result)
    counts, totals = result["counts"], result["totals"]
    stream.publish("tool_result", {"step": 2, "ok": True, "tool": TOOL["gst_2b"], "data": {"counts": counts, "books_only": len(result["books_only"]), "g2b_only": len(result["g2b_only"]),
                                                                                         "totals": {k: str(v) for k, v in totals.items()}, "sheets_used": used_sheets}})
    files = [_file_meta(service, prepared, by_role["2b"][0], "GSTR-2B"), _file_meta(service, prepared, by_role["books"][0], "Purchase register")]
    content = (f"Matched the purchase register ({totals['books_lines']:,} lines) with GSTR-2B ({totals['g2b_lines']:,} lines): **{counts['Absolute Match']}** Absolute Match, "
               f"**{counts['Potential Match']}** Potential Match, **{counts['Mismatch']}** Mismatch (tax differs by more than ₹{result['tolerance']}), "
               f"**{len(result['books_only'])}** in Books only, **{len(result['g2b_only'])}** in GSTR-2B only. Tax in Books {_fmt(totals['books_tax'])}; in GSTR-2B {_fmt(totals['g2b_tax'])}; "
               f"Books only {_fmt(totals['books_only_tax'])}; GSTR-2B only {_fmt(totals['g2b_only_tax'])}.")
    worst = [p for p in result["pairs"] if p["label"] == "Mismatch"][:5]
    if worst:
        content += "\n\n" + "\n".join(f"- Mismatch: Books {p['b'].number} / GSTR-2B {p['g'].number} ({p['g'].gstin or p['b'].gstin}), tax difference {_fmt(p['diff'])}" for p in worst)
    origin_text, origins = _origin(inputs, pasted_tables, files)
    if origin_text and pasted_tables:
        content += "\n\n" + origin_text
    assumptions = ["Day-first dates (03-04-2025) were read as day/month/year.", f"Pairing: strictest rule first (exact GSTIN and invoice number, then ignoring punctuation, FY references and leading zeros, "
                   "then 12-character GSTIN or PAN, one extra word in the number); credit and debit notes only pair with notes; amounts are compared with a ₹10 rounding tolerance."]
    if pasted_tables:
        assumptions.append(origin_text)
    if not reliable:
        assumptions.append("The purchase register has no taxable value column, so taxable value was not compared.")
    unreadable = sum(i["dates_not_read"] for i in infos)
    limits = ["Not ported from the reference tool: split-invoice netting, the keying-error and stolen-slot passes, company-GSTIN scoring, GSTR-2A, vendor and registration dashboards."]
    if unreadable:
        limits.append(f"{unreadable} invoice date(s) could not be read; those lines were compared without a date.")
    pair_cols = ["Result", "Invoice (Books)", "Invoice (2B)", "Supplier GSTIN", "Supplier", "Books tax", "2B tax", "Difference", "Matched on"]
    pair_rows = [[p["label"], p["b"].number, p["g"].number, p["g"].gstin or p["b"].gstin, p["g"].name or p["b"].name, gst._signed_total(p["b"]),
                  gst._signed_total(p["g"]), p["diff"], p["matched_on"]] for p in result["pairs"]]
    only_rows = [["In Books only", b.number, "", b.gstin, b.name, gst._signed_total(b), "", "", ""] for b in result["books_only"]] + \
                [["In GSTR-2B only", "", g.number, g.gstin, g.name, "", gst._signed_total(g), "", ""] for g in result["g2b_only"]]
    attention = [r for r in pair_rows if r[0] != "Absolute Match"] + only_rows
    report = _report(service, prepared, plan, "GSTR-2B vs purchase register: invoice reconciliation", content.split("\n\n")[0].replace("**", ""),
                     [["Purchase register lines", totals["books_lines"]], ["GSTR-2B lines", totals["g2b_lines"]], *[[k, v] for k, v in counts.items()],
                      ["In Books only", len(result["books_only"])], ["In GSTR-2B only", len(result["g2b_only"])], ["Rounding tolerance (rupees)", result["tolerance"]]],
                     [m.table(pair_cols, pair_rows, "Matched pairs"),
                      m.table(["Supplier GSTIN", "Supplier", "Books tax", "2B tax", "Difference", "Pairs", "Mismatch", "Books only", "2B only"],
                              [[v["gstin"], v["name"], v["books_tax"], v["g2b_tax"], v["difference"], v["pairs"], v["mismatch"], v["books_only"], v["g2b_only"]] for v in vendors], "Vendor summary")],
                     [m.table(pair_cols, attention[:500] or [["", "", "", "", "None", "", "", "", ""]], "Pairs and lines to review", total_rows=len(attention),
                              note="First 500 shown." if len(attention) > 500 else "")], assumptions, limits, by_role["2b"] + by_role["books"])
    finance = {"kind": "gst_2b", "inputs": origins, "summary": {"counts": counts, "books_only": len(result["books_only"]), "g2b_only": len(result["g2b_only"]),
                                             "totals": {k: str(v) for k, v in totals.items()}}, "assumptions": assumptions, "limitations": limits}
    _finish(service, prepared, plan, references, stream, "gst_2b", content=content, finance=finance, report=report, files=files,
            xlsx_writer=lambda target: gst_workbook.write_invoice_recon(target, result, vendors, files), dataset_ids=_real_ids(by_role["2b"] + by_role["books"]))


# ----------------------------------------------------------------------- ROU

def _run_rou(service: Any, prepared: Any, plan: Any, references: list[dict[str, Any]], stream: Any, hints: dict[str, Any]) -> None:
    inputs, words, source = hints["_inputs"], hints["_words"], hints["_source"]
    leases: list[dict[str, Any]] = []
    files: list[dict[str, Any]] = []
    datasets: list[dict[str, Any]] = []
    assumed: list[str] = []
    pasted_tables: dict[str, ci.PastedTable] = {}
    stated: list[str] = []
    interest_after = bool(re.search(r"corrected interest|interest (?:on|after) (?:the )?balance after|effective interest after", words, re.I)) or bool(inputs.value("corrected_interest"))
    if hints.get("reporting_date"):
        inputs.state("reporting_date", hints["reporting_date"], source)
    found_date = inputs_mod.reporting_date_from_text(words)
    if found_date:
        inputs.state("reporting_date", found_date.isoformat(), source)
    states_the_lease = any(k != "reporting_date" for k in inputs.facts) or capabilities._lease_facts(words, inputs.tables)  # the message states the lease: evidence selected earlier is not read for it
    if data_tools.tabular_selection(prepared) and not states_the_lease:
        datasets = _datasets(service, prepared, stream) or []
        store = service.platform.datasets.store
        errors = []
        for dataset in datasets:
            try:
                found, info = inputs_mod.leases_from_dataset(store, dataset)
            except inputs_mod.MissingColumns as error:
                errors.append(error)
                continue
            leases += found
            files.append(_file_meta(service, prepared, dataset, "Lease register"))
        if not leases:
            return _fail(service, prepared, stream, "missing_columns", _missing_message(errors[0]) if errors else "No lease rows with a start date and a rent could be read.") if errors \
                else _fail(service, prepared, stream, "no_leases", "No lease rows with a start date and a rent could be read from the attached file.")
    elif inputs.tables:  # a lease register pasted in the message: every row must be complete
        table = inputs.tables[0]
        problems = ci.validate_leases(table)
        if problems:
            inputs.tables = []
            return _ask_inputs(service, prepared, references, stream, "rou", plan, "I cannot use the pasted lease table because " + "; ".join(problems) +
                               ". Attach the lease register (Excel or CSV), or paste a complete table. I have not filled in or guessed any value.", "attach_or_paste", inputs, asked=["attach_or_paste"])
        dataset = ci.dataset_like(table, 1, name=f"Pasted table: {table.label or 'lease register'} (chat)")
        pasted_tables[dataset["id"]] = table
        leases, _info = inputs_mod.leases_from_dataset(ci.PastedStore(service.platform.datasets.store, pasted_tables), dataset)
        files.append(_file_meta(service, prepared, dataset, "Lease register"))
        datasets = [dataset]
    else:  # lease terms written in the messages: only what was written is used
        notes, ambiguities = ci.lease_facts(words, inputs, source, hints.get("asked"))
        for name in list(inputs.conflicts):
            ambiguities.append(f"{name.replace('_', ' ')}: {' and '.join(str(v) for v in inputs.conflicts[name])}")
            inputs.facts.pop(name, None)
        inputs.conflicts.clear()
        if ambiguities:
            return _ask_inputs(service, prepared, references, stream, "rou", plan, "You gave more than one value, so I have not chosen one. " + "; ".join(ambiguities) +
                               ". Which should I use? (Reply with the value.)", "lease_inputs", inputs,
                               asked=[{"ibr": "ibr", "rent": "rent", "payment timing": "timing"}.get(a.split(":")[0].lower(), a.split(":")[0].lower()) for a in ambiguities][:1])
        missing = ci.lease_missing(inputs)
        if missing:
            return _ask_inputs(service, prepared, references, stream, "rou", plan, ci.question_for(missing, inputs) + " Reply with those details in your own words.", "lease_inputs", inputs, asked=missing)
        leases = [ci.lease_from_inputs(inputs)]
        assumed = list(inputs.notes)
        stated = [n for n in ci.LEASE_FIELDS if n in inputs.facts] + [n for n in ("escalation", "corrected_interest", "idc", "incentive") if n in inputs.facts]
        files.append({"role": "Lease terms", "filename": "Stated in chat (not uploaded evidence)", "evidence_id": "none (stated in chat)", "sha256": None, "rows": 1, "sheet": None,
                      "origin": ci.USER})
    for lease in leases:
        if interest_after:
            lease["interestAfterPayment"] = True
        problems = rou.validate(lease)
        if problems:
            return _fail(service, prepared, stream, "lease_incomplete", f"The lease '{lease.get('name')}' is missing {', '.join(problems)}. Nothing was produced.")
    when = inputs.value("reporting_date")
    reporting = date.fromisoformat(when) if when else None
    if reporting is None:
        first = min(rou.as_date(l["startDate"]) for l in leases)
        year = first.year + (1 if first.month > 3 else 0)
        options = [f"31 March {y}" for y in range(year, year + 4)]
        return _ask_inputs(service, prepared, references, stream, "rou", plan, "As at which date should the balance sheet position and the maturity profile be calculated? "
                           "The schedules themselves cover the whole lease.", "reporting_date", inputs, options=options, asked=["reporting_date"])
    stream.publish("tool_start", {"step": 2, "tool": TOOL["rou"], "arguments": {"leases": len(leases), "reporting_date": reporting.isoformat()}})
    built = [rou.compute(l) for l in leases]
    positions = [rou.position_at(l, reporting) for l in leases]
    totals = {"closing_liability": rou.r2(sum(p["closing_liab"] for p in positions)), "rou_nbv": rou.r2(sum(p["closing_rou"] for p in positions)),
              "interest": rou.r2(sum(p["interest"] for p in positions)), "depreciation": rou.r2(sum(p["dep"] for p in positions)),
              "payments": rou.r2(sum(p["payments"] for p in positions)), "current": rou.r2(sum(p["split"]["current"] for p in positions)),
              "non_current": rou.r2(sum(p["split"]["non_current"] for p in positions))}
    notes = [f"{l.get('name')}: {n}" for l, b in zip(leases, built) for n in b["notes"]]
    stream.publish("tool_result", {"step": 2, "ok": True, "tool": TOOL["rou"], "data": {"leases": len(leases), "reporting_date": reporting.isoformat(), "totals": totals,
                                                                                    "initial_liabilities": [b["initial_liability"] for b in built], "notes": notes}})
    content = (f"Calculated the Ind AS 116 schedule for **{len(leases)}** lease(s) as at **{reporting:%d %B %Y}**: lease liability **{_fmt(totals['closing_liability'])}** "
               f"(current {_fmt(totals['current'])}, non-current {_fmt(totals['non_current'])}), right-of-use asset (net) **{_fmt(totals['rou_nbv'])}**. "
               f"For the period from {positions[0]['period_start']:%d %b %Y}: depreciation {_fmt(totals['depreciation'])}, interest {_fmt(totals['interest'])}, payments {_fmt(totals['payments'])}.")
    if len(leases) == 1:
        content += f" Initial lease liability {_fmt(built[0]['initial_liability'])}; right-of-use cost {_fmt(built[0]['rou_cost'])}; rent paid {built[0]['payment_timing']}."
    warnings = bool(notes)
    if notes:
        content += "\n\n**Please review:** " + " ".join(notes)
    origin_text, origins = _origin(inputs, pasted_tables, files, stated)
    if pasted_tables or stated:
        content += "\n\n" + origin_text + (" Nothing else was assumed about the lease." if stated else "")
    assumptions = assumed + ([origin_text] if (pasted_tables or stated) else []) + [f"Monthly rate is IBR / 12 / 100; interest is charged on the {built[0]['interest_basis']} (the reference tool's basis unless corrected interest was requested).",
                             "Depreciation is straight-line over the original term; a reassessment re-spreads the carrying amount over the remaining term.",
                             "Day-first dates (03-04-2025) in a lease register are read as day/month/year."]
    limits = ["The security-deposit schedule, goal-seek of the rate, and the Para 52-60 disclosure sheet of the reference tool are not included.",
              "The period figures run from 1 April of the reporting year (or the lease start, if later) to the reporting date."]
    summary_rows = [[l.get("name"), rou.num(l.get("baseRent")), p["opening_rou"], p["additions"], p["dep"], p["closing_rou"], p["opening_liab"], p["interest"], p["payments"],
                     p["closing_liab"], p["split"]["current"], p["split"]["non_current"]] for l, p in zip(leases, positions)]
    mats = [rou.maturity(l, reporting) for l in leases]
    report = _report(service, prepared, plan, "ROU lease schedule (Ind AS 116)", content.split("\n\n")[0].replace("**", ""),
                     [["Leases", len(leases)], ["Reporting date", reporting.isoformat()], ["Lease liability", totals["closing_liability"]], ["Current", totals["current"]],
                      ["Non-current", totals["non_current"]], ["ROU asset (net)", totals["rou_nbv"]], ["Depreciation (period)", totals["depreciation"]], ["Interest (period)", totals["interest"]]],
                     [m.table(["Lease", "Rent / month", "Open ROU", "Additions", "Depreciation", "ROU NBV", "Open liability", "Interest", "Payments", "Close liability", "Current", "Non-current"], summary_rows, "Summary by lease"),
                      m.table(["Lease", "Within 1 year", "1 to 2 years", "2 to 5 years", "More than 5 years", "Total undiscounted"],
                              [[l.get("name"), x["y1"], x["y12"], x["y25"], x["y5"], x["total"]] for l, x in zip(leases, mats)], "Maturity profile (undiscounted)")],
                     [m.table(["Note"], [[n] for n in notes] or [["No items need attention."]], "Items needing attention")], assumptions, limits, datasets)
    finance = {"kind": "rou", "inputs": origins, "summary": {"leases": len(leases), "reporting_date": reporting.isoformat(), "totals": totals}, "assumptions": assumptions, "limitations": limits,
               "warnings": warnings}
    _finish(service, prepared, plan, references, stream, "rou", content=content, finance=finance, report=report, files=files,
            xlsx_writer=lambda target: rou_workbook.write_workbook(target, leases, reporting, files, prepared_by=f"GenesisAI for {prepared.user.get('full_name') or 'the reviewer'} (draft)"),
            dataset_ids=_real_ids(datasets))


for _kind in KINDS:  # the engines announce their handler to the registry; the assistant does not name them
    capabilities.bind(_kind, run)
